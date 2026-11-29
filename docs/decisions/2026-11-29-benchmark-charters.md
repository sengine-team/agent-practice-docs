---
Status: draft
Owner: docgraph
Created: 2026-11-29
Last verified: 2026-11-29
Kind: decision
Level: I1
---

# Proposed ownership of scripts and benchmarks

## Agent Index

- **Kind:** decision
- **Status:** draft
- **Level:** I1
- **Last verified:** 2026-11-29
- **Audience:** decision-record
- **Read when:** reviewing Docgraph identity or module ownership.
- **Search terms:** branding, compatibility, benchmark charters, refactor
- **Relates to:** [refactor plan](../plans/2026-11-29-docgraph-refactor.md)

## Context

The scripts charter assigns 5,813 nonblank lines to one owner. Release tooling and retrieval experiments have different consumers and failure modes.

## Decision

Proposed for owner approval. Separate release and verification scripts, retrieval experiments, and runtime experiments in Sprawl. Assign the existing files in place. A single benchmark charter would contain 4,244 lines at birth, above the 4,000-line review threshold.

## Consequences

The proposal gives each group a measured budget and import contract. The current charter stays in force until approval. The plan lists the consumers to update and the checks required before adopting the rules.

## Supersedes / Superseded-by

None.
