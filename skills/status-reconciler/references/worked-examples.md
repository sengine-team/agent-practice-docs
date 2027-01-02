# Worked example for `status-reconciler`

## Two conflicts in one document

A spec fixture declares `implemented` in frontmatter and `draft` in the Agent Index.
It also declares both `spec` and `plan`. The checker reports two advisory findings,
one per field. A strict check can pass with both still present.

Handle each field separately. With only those declarations, return `null` for
status and route kind to the owner. If implementation evidence later establishes
that the described behavior shipped, propose `implemented` for status and cite
that evidence. The kind question stays open. Copying one metadata block over the
other would clear both findings and silently choose a document kind.

To check the distinction, run the `agent-practice-docs` repository tests from
its root:

```sh
pytest -q tests/workflows/documents/checks/test_checks.py -k field_conflict
```

The fixture checks the two field names, distinct issue IDs, and advisory severity.
The evidence assessment above is the reconciler's decision.
