---
Status: active
Owner: agent-practice-docs
Created: 2026-10-16
Last verified: 2026-12-15
Kind: decision
Level: C1
---

# Keep sibling-repository links external to each graph

A linked [sidecar](../features/sidecar-docs.md) defines an explicit workspace with a docs root and an application root. The sibling-repository policy below applies to independent graphs.

## Agent Index

- **Kind:** decision
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-12-15
- **Audience:** decision-record
- **Read when:** linking a governed document to another repository or interpreting local file URI links.
- **Search terms:** sibling repository, external link, file URI, repo boundary, Markdown parser, explicit navigation.
- **Relates to:** [remaining roadmap](../plans/2026-10-16-roadmap-completion.md), [lifecycle and path boundaries](../architecture/lifecycle-engines.md).
- **Evidence:** `src/agent_practice_docs/core/parse.py`, `src/agent_practice_docs/index/indexer.py`, `src/agent_practice_docs/interfaces/mcp/__init__.py`, `tests/workflows/documents/checks/test_cross_repo_links.py`.

## Context

Each Agent Practice Docs index owns one repository. A relative link that escapes that repo is dangling, and a leading-slash Markdown path is interpreted inside the repository rather than as an unrestricted host path. Those rules prevent a link from expanding graph ownership or authorizing an off-repo body read.

An invented two-repository probe confirmed those boundaries through the installed MCP. Both a relative sibling path and a raw absolute host path produced one dangling error. Requesting the sibling body through the first repo was rejected. Selecting the destination repo explicitly returned its requested section.

The same probe exposed a misleading result: a `file://` link produced no dangling error because upstream MarkdownIt rejected the link before graph analysis. A source regression test confirmed that the parser returned no link at all. This is an analysis gap, not proof that the installed runtime understands local file links.

## Decision

Keep repository graphs separate. Use a canonical HTTPS URL for portable links to another repository when one exists. Use a local file URI only after confirming that the actual consuming client opens that target through its configured mounts and opener. Generate the URI from the absolute path, with spaces and other reserved characters encoded. Local file URIs remain dependent on the host path and container mounts; they are not portable repo identities.

If file-URI navigation is unavailable or unverified, use the canonical HTTPS URL when available. Otherwise record the destination repository and its repo-relative path as text, and retrieve it through an explicit destination-repo request. Do not infer opener support from a successful integrity check.

Recognize `file://` links in the Agent Practice Docs project’s analysis-only Markdown parser and classify them as external. The parser never renders, opens or fetches a target. Keep the upstream rejection behavior for other prohibited schemes. Do not relax repository containment, merge sibling nodes into the source graph or automatically load a linked repository.

To retrieve a sibling document, select its repository explicitly and request its repo-relative path through CLI or MCP. A link is a navigation hint, not permission to traverse the original repo's boundary. Integrity checks do not validate an external target's existence, contents, access rights or freshness; check the destination separately when relying on it.

## Verification

The source regression uses two real Git repositories, including a directory with a space. It checks relative, raw absolute, and encoded file-URI links. It verifies classification and expected dangling findings. It also verifies a graph containing only its own document, rejection of an escaping body request, and successful section retrieval from the selected destination repo. Separate cases preserve rejection of JavaScript, VBScript, and HTML data links.

The focused parser and sibling-link run passed 25 tests. The combined source slice passed 71 focused tests, lint, formatting, type checks, and the backstop gate. An independent correctness recheck found no actionable findings. The final serial suite passed 1,355 tests with three skipped. The parser fix is merged into local master at `cf87fe8`.

Installed 0.10.1 remains unchanged and still skips file-URI analysis. The installed probe proves the existing read boundary and explicit destination retrieval only.

## Consequences

Cross-repository links do not become dependency edges validated by the source repository. Their owners must maintain external locations separately. A successful source check cannot establish fleet-wide navigation or GUI opener behavior.

This decision does not change household roots, record data, existing vectors or live links. Household latency and any migration of its links remain separate verification work. The source parser fix has passed its gates. It must ship in a new version before installed consumers gain this analysis behavior.

## Supersedes / Superseded-by

No prior decision is superseded. This records the accepted sibling-link choice under the owner's remaining-roadmap request. Substantive policy review and the focused recheck found no actionable findings. It does not close unrelated host or retrieval obligations.

On 2026-11-23, Agent Practice Docs updated how it classifies leading-slash Markdown
destinations. Integrity checks now skip external absolute paths as well as
file URIs. The checkout boundary and explicit sibling retrieval still apply.
See [Markdown link resolution](../architecture/lifecycle-engines.md).
