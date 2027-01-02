# Worked examples for `doc-migrator`

## Worked case: two ledger rows name the same spec

Before assigning a status, check the source rows for the document. The planner
normalizes paths such as `specs/export.md` and `docs/specs/export.md` to the
same key. Its JSON keeps the last parsed row for that key, even when an earlier
row has a later date. An empty `owner_decisions` list can therefore hide a
disagreement.

Replay the case with Git, a POSIX shell, `mktemp`, `jq` and the Agent Practice
Docs CLI on PATH. The two runs use the same spec and the same ledger entries.

```sh
(
  set -eu
  fixture=$(mktemp -d)
  cd "$fixture"
  git init -q
  mkdir -p docs/specs
  printf '# Export\n' > docs/specs/export.md
  git add docs/specs/export.md
  header='| subsystem | status | kind | date | doc | conf | open | superseded_by |'
  rule='| --- | --- | --- | --- | --- | --- | --- | --- |'
  later='| export | partially-implemented | spec | 2026-06-24 | specs/export.md | high | 1 | |'
  earlier='| export | implemented | spec | 2026-06-23 | docs/specs/export.md | high | 0 | |'
  run_plan() {
    printf '%s\n' "$header" "$rule" "$1" "$2" > docs/ledger.md
    git add docs/ledger.md
    agent-practice-docs migrate-docs plan --ledger docs/ledger.md --json > plan.json
    jq -c '[(.ledger_records | length), .statuses_to_declare[0].target_status,
            (.owner_decisions | length)]' plan.json
  }
  run_plan "$later" "$earlier"
  run_plan "$earlier" "$later"
  git diff --exit-code -- docs/specs/export.md
)
```

The first run prints `[1,"implemented",0]`. Reversing the rows prints
`[1,"partial",0]`. The final Git diff is empty. Row order alone changed the
proposal. For this fixture, leave the spec untouched and record the open
question of whether any export behavior was missing on June 24. Cite both rows.
For a real export, inspect the cited implementation, acceptance tests or a
decision that explains the conflicting entries. If those establish the current state,
use that evidence to resolve the question. Otherwise retain it for the owner.
