# Append-only and limited edits

An append-only or limited edit does not waive required review of durable prose. When authorization
restricts the editable region, use a full scratch copy with the editable interval marked. The
scratch-file exclusion prevents recursive review of workflow artifacts; it does not exempt durable
prose carried in scratch. Keep the same reviewer count and review order as the main workflow.

Before review, record the source path, its exact bytes, and the authorized insertion point or
replacement span. Record the exact original bytes of that span. Copy the proposed prose verbatim to
scratch. Include enough surrounding text as read-only context to judge its meaning. Obtain frozen
regions from the real document. Combine them with project and workflow constraints. Map every
protected region within the excerpt to its exact scratch bytes. Freeze context and all source bytes
outside the authorized span. Give the reviewer and final editor the combined frozen contract, source
facts, and exact editable scratch span. Select reviewers under the existing policy. Do not broaden
authorization to make a rewrite easier. In step 8, prepare the session with `--editable-lines`
covering the authorized span.

Apply steps 2–9 to this scoped target. Recompute the real document's frozen regions after any
authorized source revision and refresh the scratch mapping before rechecks or final editing. The
editor returns a fact-preservation ledger covering every claim, quantity, name, condition, and
qualification in the original changed prose, plus its untouched regions and rubric verdict.

After the final editor, validate the ledger and frozen scratch bytes read-only. Transfer only the
reviewed editable prose to the authorized source span. Transfer it only if the source still matches
the recorded bytes. This exact transfer is part of the final editing step, not another author
revision. Verify that the resulting source equals the recorded source with only that insertion or
replacement. Run step 9 on the real document. An append must preserve the entire original byte
prefix. If source drift, a ledger failure, or a protected-byte mismatch occurs, leave the source
untouched, mark the workflow `incomplete`, and report the mismatch. Do not repair it through an
unreviewed edit or recursive review. A verdict covers the changed prose only, not unchanged
historical entries.
