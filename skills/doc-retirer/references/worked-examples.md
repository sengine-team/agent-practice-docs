# Worked examples for `doc-retirer`

## Worked example: a new link after review

A retirement plan names a superseded architecture document and its replacement.
After review, someone links to the old document from the root governance file.
The replacement still exists and the candidate file itself has not changed.

Rebuild the plan and inspect the new inbound link before applying it. Checking
only the candidate's contents would save a scan but miss a reader who now
depends on that path. Decide where the new link should lead by reading its
surrounding sentence.

The `agent-practice-docs` repository regression test adds that link between
planning and applying. Applying the reviewed plan raises `PlanChangedError` and
the old file remains in place. Run it from the `agent-practice-docs` repository
root:

```sh
pytest -q tests/workflows/retire/apply/test_doc_retire_apply_guards.py -k governance_ref_is_added_after_review
```

## Worked example: another repository links to the retiring page

The Architecture and Writing Code READMEs link to the Docs manual on the
`master` branch. Suppose only the Docs repository can change. Can the manual
move to `docs/guide.md` without breaking either reader's link?

Use ripgrep from the Docs checkout with both consumer checkouts beside it.
This read-only search should show one matching URL in each README. Read the
whole URL to identify the branch, path and any heading fragment. If either
checkout is missing, record that consumer as unchecked.

```sh
rg -n -F 'agent-practice-docs/blob/master/docs/user-manual.md' \
  ../agent-practice-architecture/README.md ../agent-practice-writing-code/README.md
```

Both observed URLs end at `docs/user-manual.md` with no fragment. Replay the
move below with Git, a POSIX shell, `mktemp`, and the Agent Practice Docs CLI
on PATH. The commands use a new temporary Git repository. Staging the files
makes them visible to Git-based discovery without requiring a commit or a Git
author identity.

```sh
(
  set -eu
  fixture=$(mktemp -d)
  cd "$fixture"
  git init -q
  mkdir docs
  printf '# Index\n\n[Manual]%s\n' '(docs/user-manual.md)' > README.md
  printf '# Manual\n' > docs/user-manual.md
  git add README.md docs/user-manual.md
  agent-practice-docs neighbors docs/user-manual.md

  git mv docs/user-manual.md docs/guide.md
  printf '# Index\n\n[Manual]%s\n' '(docs/guide.md)' > README.md
  git add README.md
  agent-practice-docs check --types dangling --strict --summary
  test ! -e docs/user-manual.md

  printf '# Manual\n\nRead the [current guide]%s.\n' '(guide.md)' > docs/user-manual.md
  git add docs/user-manual.md
  agent-practice-docs neighbors docs/user-manual.md
  agent-practice-docs check --types dangling --strict --summary
)
```

The first neighbors call reports an incoming link from `README.md`. After the
move, the strict check reports `total=0` even though the path named by both
consumer URLs is absent. That check covers the producer's local links.

Keep the short page at the old path while the consumers still use it. The
second neighbors call shows an outgoing link from the old page to
`docs/guide.md`. The final check reports `total=0`. Readers now have an extra
click, and the producer maintains one copy of the instructions. Record both
consumer paths and the retained page in the retirement manifest. Reconsider
deletion when both consumer links point to the replacement. A URL with a
heading fragment also needs that anchor to resolve.
