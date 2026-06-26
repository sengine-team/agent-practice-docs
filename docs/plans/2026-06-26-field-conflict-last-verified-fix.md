---
Status: draft
Owner: docgraph
Created: 2026-06-26
Last verified: 2026-06-26
Kind: plan
Level: I2
---

# Field-Conflict `last_verified` Fix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stop `detect_field_conflicts` from flagging same-instant-different-format `last_verified` values as a conflict, and lock the behavior with two tests.

**Architecture:** One-line behavior change in `src/docgraph/conflicts.py` — the `last_verified` branch's temporal parse falls back to `datetime` after `date`. Plus two characterization/regression tests.

**Tech Stack:** Python 3, pytest, ruff.

## Agent Index

- **Kind:** plan
- **Status:** draft
- **Level:** I2
- **Last verified:** 2026-06-26
- **Read when:** implementing the field-conflict last_verified fix.
- **Search terms:** last_verified, datetime fallback, conflicts.py, field_conflict test.

Implements [the spec](../specs/2026-06-26-field-conflict-last-verified-fix-design.md).

## Global Constraints

- Compare **normalized raw** values; never coerce to enums.
- Behavior change is limited to the `last_verified` branch; status/kind/level untouched.
- New imports go at the TOP of the test file (repo `ruff check .` enforces E402).
- Commit messages end with:
  `Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>`
  `Claude-Session: https://session.example.invalid/redacted`

## File Structure

- Modify `src/docgraph/conflicts.py` — replace `_try_date` with `_parse_temporal` (date→datetime fallback).
- Modify `tests/test_conflicts.py` — add two tests (same-date-different-format; `abandoned` suppression).

---

### Task 1: datetime fallback + tests

**Files:**
- Modify: `src/docgraph/conflicts.py` (`_try_date` → `_parse_temporal`, used by `_values_conflict`)
- Test: `tests/test_conflicts.py`

**Interfaces:**
- Consumes: existing `detect_field_conflicts(block, metadata) -> list[FieldConflict]`; `_norm_scalar`; `FieldConflict(field, agent_index, frontmatter)`.
- Produces: `last_verified` same-instant-different-format is not a conflict.

- [ ] **Step 1: Write the tests**

Add to `tests/test_conflicts.py` (helper `_fields` already exists in the file):

```python
def test_last_verified_same_date_different_format_no_conflict():
    out = detect_field_conflicts(
        {"last_verified": "2026-06-26"}, {"last_verified": "2026-06-26T00:00:00"}
    )
    assert out == []


def test_abandoned_status_pair_is_suppressed():
    assert detect_field_conflicts({"status": "abandoned"}, {"status": "implemented"}) == []
    assert detect_field_conflicts({"status": "implemented"}, {"status": "abandoned"}) == []
```

- [ ] **Step 2: Run the tests — confirm the RED one fails for the right reason**

Run: `uv run pytest tests/test_conflicts.py -k "same_date_different_format or abandoned" -v`
Expected: `test_last_verified_same_date_different_format_no_conflict` FAILS (currently flagged a conflict because `date.fromisoformat("2026-06-26T00:00:00")` raises, so the branch returns `True`). `test_abandoned_status_pair_is_suppressed` PASSES already (the dead-status set already includes `abandoned`) — it is a characterization test locking that behavior.

- [ ] **Step 3: Add the datetime fallback**

In `src/docgraph/conflicts.py`, add `datetime` to the import:

```python
from datetime import date, datetime
```

Replace `_try_date` with:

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

In `_values_conflict`, change the two `_try_date(...)` calls in the `last_verified` branch to `_parse_temporal(...)`:

```python
        a, b = _parse_temporal(agent_index), _parse_temporal(frontmatter)
```

- [ ] **Step 4: Run the tests + full file + lint**

Run: `uv run pytest tests/test_conflicts.py -v`
Expected: all pass (both new tests green; no regression).
Run: `uv run ruff check src/docgraph/conflicts.py tests/test_conflicts.py`
Expected: clean.

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/conflicts.py tests/test_conflicts.py
git commit -m "fix(conflicts): last_verified same-instant-format is not a conflict

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>
Claude-Session: https://session.example.invalid/redacted"
```

---

## Self-Review

- **Spec coverage:** datetime fallback (Task 1 Step 3) ✓; same-date no-conflict test ✓; `abandoned` suppression test ✓; different-date test already exists (not duplicated) ✓; raw fallback for unparseable preserved (the `else` path is unchanged) ✓.
- **Placeholder scan:** all code concrete; expected outputs given.
- **Type consistency:** `_parse_temporal(str) -> date | None` used in both `_values_conflict` calls.
