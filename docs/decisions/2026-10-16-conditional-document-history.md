---
Status: active
Owner: agent-practice-docs
Created: 2026-10-16
Last verified: 2026-12-15
Kind: decision
Level: I1
---

# Keep document-history retrieval conditional on its product goal

The [intent map](../context/intent-map.md#deferred-work) keeps document-evolution queries deferred. Sidecar resolution adds a second source root for current references. It adds no historic revision search.

## Agent Index

- **Kind:** decision
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Audience:** decision-record
- **Read when:** deciding whether the current roadmap authorizes Git-backed historical retrieval.
- **Search terms:** Git history, conditional roadmap, document evolution, deleted content, build decision.
- **Relates to:** [history research](../research/2026-06-26-git-backed-doc-history-research.md), [intent map](../context/intent-map.md), [roadmap](../plans/2026-10-16-roadmap-completion.md), [memory V1](../specs/2026-10-16-scoped-memory-v1.md).

## Context

Git-backed historical retrieval remains conditional research in this roadmap run. The owner's current request is to finish the remaining Agent Practice Docs roadmap. The roadmap requires an explicit decision about whether that request activates the history proposal's conditional product goal; it does not record a prior history build decision. Implementation is required if that goal is active.

The [intent map](../context/intent-map.md) calls Git-backed document history research-level work, recommended if document-evolution reasoning becomes a product goal. The research's “Research Position” states the same condition. Its “Conclusions” remains conceptual, and “What this does NOT establish” explicitly withholds a build decision, committed schema and cost benchmark. The accepted memory V1 scope separately excludes Git-history retrieval.

The research identifies unresolved choices about ref scope, changed snapshots versus full presence, index and embedding costs, unreachable objects, garbage collection and deleted-content privacy. The roadmap request supplies no choices for these questions or concrete historical-query acceptance criteria.

## Decision

Keep Git-backed historical retrieval as conditional research in this roadmap run. The main agent makes this scope decision on 2026-10-16 under the owner's instruction to reconcile the roadmap. This is an interpretation of the existing condition, not a new owner approval or a claim that historical retrieval exists.

A request to finish the roadmap does authorize adjudicating the proposal. It does not, by itself, establish the separate document-evolution product goal. Implement the accepted memory V1 scope and current-document retrieval obligations. Preserve the history proposal and its unresolved design questions for an explicit build decision.

Reopen history implementation when an explicit product decision adopts document-evolution queries as a product goal. Before implementation, write and review a design that resolves ref scope, changed snapshots versus full presence, cost limits, unreachable objects, garbage collection and deleted-content privacy. Include historical-query acceptance criteria and preserve separate historical authority, tables, tools and result labels.

## Consequences

The current run can complete the conditional-goal adjudication without claiming the history feature is implemented. History design and implementation remain deferred under their original condition. The final roadmap audit must identify that exclusion and its evidence; it must not relabel the research as completed implementation.

This decision leaves the research available and its questions open. It adds no historical indexing, reflog access, deleted-content retention or memory V1 scope. A later product decision can activate the work without undoing the accepted current-document and memory boundaries.

## Supersedes / Superseded-by

None. This decision records the current roadmap scope. It preserves the research recommendation and its original condition.
