---
Status: active
Owner: agent-practice-docs
Created: 2026-10-16
Last verified: 2026-12-15
Kind: decision
Level: I1
---

# Retain the recorded conditional limits after verifying their mitigations

The audit below records the October source and corpus. The current [semantic architecture](../architecture/retrieval-semantic.md) also covers remote transport. The remote transport tests do not re-run the original cross-worktree contention experiment. The [intent map](../context/intent-map.md#deferred-work) tracks the deferrals.

## Agent Index

- **Kind:** decision
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Audience:** decision-record
- **Read when:** auditing deferred daemon, abandonment or temporal-comparison work.
- **Search terms:** conditional defects, cross-worktree sharing, subject_paths, per-document mapping, non-zero-padded dates, WNOHANG, reaper.
- **Relates to:** [deferred work](../context/intent-map.md#deferred-work), [roadmap](../plans/2026-10-16-roadmap-completion.md), [semantic architecture](../architecture/retrieval-semantic.md), [lifecycle architecture](../architecture/lifecycle-engines.md).

## Context

The roadmap requires an evidence-backed audit of four deferred items. The [intent map](../context/intent-map.md#deferred-work) records their original conditions and accepted limits. This audit uses source commit `cdf8bf5` and the [verification receipt](../research/data/2026-10-16-conditional-defect-audit.json). It does not treat older architecture verification dates as fresh implementation evidence.

The audit ran 33 scoped regressions successfully. It inspected 80 verification-date fields across all 42 Markdown files discovered under the current configuration. Two short, concurrent connect-only probes from different worktrees reached the same shared CPU socket and succeeded. These probes are not a stress test or proof that contention cannot occur.

## Decision

Keep the recorded deferrals and accepted limits, with the confirmed `subject_paths` defect fixed in source. The main agent records this adjudication on 2026-10-16 under the owner's roadmap instruction. None of the deferred improvements below is being labelled implemented.

Cross-worktree contention remains a watch item under its original “until it bites” condition. The two probes returned successfully in about 57 and 116 milliseconds without starting private owners. Captured baseline failures do not establish a concurrent-worktree cause. Synthetic regressions verify pinned rendezvous across installs, bounded busy replies, retry budgets and connect-only clients avoiding owner PID control. This evidence supports the current mitigation for the tested cases; it does not establish general concurrency capacity or eliminate the risk.

Per-document subject mapping remains future work under the original abandonment design. The retired June 26 design, available before retirement commit `14ef4b5`, explicitly excludes it from V1. That design accepts coarse subject scope with config-narrowable paths, advisory findings and human triage. Source commit `3407605` repairs the configured-path mitigation: both velocity and churn now use `subject_paths`, which was previously accepted but ignored. Real-Git regressions cover default, unrelated and matching paths. Unrelated churn within a selected subject tree can still produce advisory candidates; no per-document map was added. Installed consumers still need the source fix released.

The non-zero-padded-date limitation remains accepted under its original condition: revisit if such dates appear in practice. The audit found no non-zero-padded values in the 80 inspected fields. It also reproduced the known false conflict between `2026-6-26` and `2026-06-26`; the limitation was not repaired. The absence finding covers this configured corpus only, not every repository or historical document.

The brief zombie window remains accepted under the recorded reaper decision. Source still waits only for the recorded PID using `WNOHANG`. Regressions verify reaping an exited child, leaving a living child alone and avoiding owner PID inspection in connect-only clients. The rejected double-fork approach remains deferred until a full nonce-and-PID handoff is designed. This audit neither provides that design nor claims a zero-window reaper.

## Consequences

The four-item audit and its triggered configured-path fix are complete for this source checkpoint. The original conditions remain visible in the intent map. Future observations can reopen the affected item; this decision supplies no blanket exclusion for new failures.

The scoped run took 70.05 seconds. It exposed a test-quality follow-up: a query-exhaustion test patches the document budget while invoking a query, so it waits the real query budget. That correction belongs to the ongoing daemon workset and must preserve production timeout behavior. The separate daemon prototype and memory promotion remain unaccepted implementation work.

Any daemon change must retain the relevant default-protocol, PID-control and busy-response proofs before integration. Final source verification, release, installed-consumer checks and the remaining documentation lifecycle audit stay open.

## Supersedes / Superseded-by

None. This decision verifies the recorded limits and a repaired mitigation; it does not replace their original conditions.
