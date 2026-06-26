---
Status: implemented
Owner: docgraph
Created: 2026-06-26
Last verified: 2026-06-26
Kind: spec
Level: I2
---

# Field-Conflict `last_verified` Fix — Design

## Agent Index

- **Kind:** spec
- **Status:** implemented
- **Level:** I2
- **Read when:** fixing the `last_verified` false positive in `detect_field_conflicts`.
- **Last verified:** 2026-06-26
- **Search terms:** field conflict, last_verified, datetime, false positive, conflicts.py.

## Problem

`detect_field_conflicts` (`src/docgraph/conflicts.py`) flags a `last_verified`
conflict when the two sources express the **same instant in different formats**
— e.g. frontmatter `2026-06-26` vs Agent Index `2026-06-26T00:00:00`. The
`_values_conflict` `last_verified` branch parses each side with
`date.fromisoformat`, which raises on the datetime string, so the same-instant
pair falls through to the "differs" result. It is a false positive that would
then trip the conflict finding and (post the conflict-aware lifecycle feature)
muddy lifecycle detection.

The red-team also found that two pieces the prior combined spec attributed to
this fix **already exist**: the `_norm_scalar` equality short-circuit, and
`abandoned` in `_status_is_dead`'s dead-status set. The only missing pieces are
the datetime fallback and two tests.

## Goals

- Same-instant-different-format `last_verified` values are **not** a conflict.
- Genuinely different dates still conflict; non-temporal/unparseable values still
  fall back to raw comparison (unchanged guarantee).
- Lock the behavior with the two missing tests.

## Non-goals

- Parsing non-ISO or non-zero-padded dates (`2026-6-26`). Those remain a raw
  comparison (see Adversarial Review).
- Any change to the other conflict fields (status/kind/level) or to the finding
  surface.

## Design

In `src/docgraph/conflicts.py`, extend the temporal parse used by the
`last_verified` branch of `_values_conflict` to try `datetime` after `date`:

```python
def _parse_temporal(raw: str) -> date | None:
    s = raw.strip()
    try:
        return date.fromisoformat(s)
    except ValueError:
        try:
            return datetime.fromisoformat(s).date()
        except ValueError:
            return None
```

Use it where the branch currently calls `_try_date`. Logic stays: if the
normalized raw strings are equal → no conflict; else if both parse to a date →
conflict iff the dates differ (so `2026-06-26` vs `2026-06-26T00:00:00` →
`date(2026,6,26) == date(2026,6,26)` → no conflict); else → raw differs →
conflict.

## Error handling

- Either side unparseable as date/datetime → raw-string comparison (already
  differs by the time we reach this branch → conflict). Preserves the
  "both-unparseable-but-different still surfaces" guarantee.
- Timezone-aware datetimes (`...+00:00`) parse via `datetime.fromisoformat`;
  `.date()` drops the offset — acceptable for day-granular `last_verified`.

## Testing

Add to `tests/test_conflicts.py`:
- same-date-different-format (`2026-06-26` vs `2026-06-26T00:00:00`) → **no** conflict.
- `abandoned` dead-status suppression (parallel to the existing
  `retired`/`superseded` test).

(The different-date-different-format → conflict case is already covered by
`test_last_verified_date_vs_datetime_conflicts`; do not duplicate it.)

## Adversarial Review

- **Non-zero-padded dates** (`2026-6-26`) fail both `date` and `datetime`
  `fromisoformat`, so `2026-6-26` vs `2026-06-26` falls to raw comparison and is
  flagged a conflict. Accepted: such values are rare, and a lenient/dateutil
  parse is out of scope (no third-party dep; YAGNI). The raw-compare result is
  at worst an advisory false positive on a malformed date — itself worth noticing.
- **Timezone/offset datetimes** reduce to their date; two offsets denoting the
  same UTC instant on different local dates could disagree — acceptable at
  day granularity and far outside real `last_verified` usage.
- **Scope creep risk:** the prior combined spec over-attributed already-present
  code to this fix. Mitigation: this spec is explicit that only the datetime
  fallback + two tests are new.

## Resolution

Implemented 2026-06-26. `_parse_temporal` (date→datetime fallback) in
`src/docgraph/conflicts.py`; tests in `tests/test_conflicts.py`
(same-instant-different-format → no conflict; `abandoned` suppression
characterization).
