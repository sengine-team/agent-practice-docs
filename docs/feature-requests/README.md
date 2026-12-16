---
Status: active
Owner: agent-practice-docs
Created: 2026-07-01
Last verified: 2026-12-15
Kind: process
Level: I1
---

# Feature Requests

Use the issue-subtype convention here for proposed work. For a walkthrough of a capability that exists in the product, use the [feature map](../features/README.md) and `agent-practice-docs new feature <slug>`.

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Read when:** filing or migrating a requested capability that is not yet a bug, spec, or implementation plan.
- **Search terms:** feature request, capability request, product request, issue subtype, request template.
- **Relates to:** [issues convention](../issues/README.md); [authoring by kind](../../AGENT-PRACTICE-DOCS.md)

## Purpose

`docs/feature-requests/` holds governed requests for new or changed capabilities.
These are not defect reports and they are not implementation specs yet. They
capture the user need, proposed behavior, acceptance criteria, constraints, and
open questions so maintainers can decide whether the request should become a spec,
plan, direct patch, or rejected/deferred item.

Feature requests use `Kind: issue` because they are triage records in the same
lifecycle family as bugs and investigations. Distinguish them with the Agent Index
field `Request type: Feature request`. By default, `docs/feature-requests/**` is
excluded from required-section enforcement through `[checks].required_section_exclude`.
This is a configurable path exclusion, not subtype-aware conformance.

## Convention

- **Location:** `docs/feature-requests/`
- **Template:** copy `docs/feature-requests/TEMPLATE.md`.
- **Filename:** `YYYY-MM-DD-short-slug.md`.
- **Metadata:** use `Kind: issue`, matching frontmatter and Agent Index `Status`,
  and `Request type: Feature request`.
- **Request state:** track request workflow separately from agent_practice_docs lifecycle:
  `Proposed`, `Accepted`, `Deferred`, `Shipped`, `Rejected`, or `Duplicate`.
- **Lifecycle mapping:** `Proposed`, `Accepted`, and `Deferred` stay
  `Status: active`; `Shipped`, `Rejected`, and `Duplicate` become
  `Status: retired` via `doc-retirer`.
- **Link it:** reference every new feature request from a governed doc such as
  [`../context/intent-map.md`](../context/intent-map.md),
  [`../context/current-state.md`](../context/current-state.md), or the accepting
  spec/plan.
- **Stage + reindex:** stage the new request, then run `agent-practice-docs reindex` and
  `agent-practice-docs check --strict` in the same turn.

## Recommended Structure

Summary · User Need / Problem · Proposed Behavior · Acceptance Criteria ·
Non-goals · Constraints / Compatibility · Evidence / Examples · Alternatives
Considered · Open Questions · Handoff Target · Resolution.

Keep the request small enough to decide. If it starts describing architecture,
split that into a spec and link it from `Handoff Target`.
