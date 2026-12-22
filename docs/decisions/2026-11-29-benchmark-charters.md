---
Status: active
Owner: agent-practice-docs
Created: 2026-11-29
Last verified: 2026-11-29
Kind: decision
Level: I1
---

# Ownership of scripts and benchmarks

## Agent Index

- **Kind:** decision
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-11-29
- **Audience:** decision-record
- **Read when:** reviewing Agent Practice Docs identity or module ownership.
- **Search terms:** branding, compatibility, benchmark charters, refactor
- **Relates to:** [refactor plan](../plans/2026-11-29-agent-practice-docs-refactor.md)

## Context

The scripts charter assigns 5,813 nonblank lines to one owner. Release tooling and retrieval experiments have different consumers and failure modes.

## Decision

The owner approved execution on 2026-11-29. Separate release and verification scripts, retrieval experiments, and runtime experiments in Sprawl. Keep the existing script paths. A single benchmark charter would hold 4,244 lines, above the 4,000-line review threshold.

## Consequences

Commit `f1caaa7` assigns each group a measured budget and adds three generated import contracts. Empty package markers let the checker see the benchmark imports. Twelve previously unmeasured import targets now appear in observe mode. The baseline stays intact for review.

## Supersedes / Superseded-by

None.
