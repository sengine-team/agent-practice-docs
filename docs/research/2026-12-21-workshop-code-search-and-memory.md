---
Status: active
Owner: agent-practice-docs
Created: 2026-12-21
Last verified: 2026-12-21
Kind: research
Level: I1
---

# How CodeSearch could recover the work behind a change

## Agent Index

- **Kind:** research
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-21
- **Audience:** investigation
- **Read when:** evaluating private session retrieval alongside Workshop code search.
- **Search terms:** CodeSearch, CodeGraph, SQLite, FTS5, agent memory, DolphinBench, session history
- **Relates to:** [Scoped memory V1](../specs/2026-10-16-scoped-memory-v1.md), [memory research](2026-06-25-agent-memory-systems-and-agent-practice-docs-extension.md)

## Goal

Give a Workshop agent one way to get from a function to the experiment that explains it.
Start with a private SQLite index of selected session records in Agent Practice Docs.
Use summaries as a table of contents and let the agent read the original evidence on demand.

A summary of a memory leak might preserve the cause and the fix. A month later, the
next developer needs the exact command that reproduced it. Can an agent recover that
command, the working directory and the output without reading the whole project history?

## Method

I compared two published evaluations with the [Workshop memory walkthrough](../features/scoped-memory.md)
and the [Markdown importer](../../src/agent_practice_docs/memory/sources.py).
I also inspected a CodeGraph pilot's Agent Ops query for the function
`_parser`. Here, CodeSearch means the task of finding code. CodeGraph is the tool
used in that pilot. The proposed connection to session history has yet to be tested.

## Evidence

### 1. Searchable logs performed well on conversation recall

[Hatchery](https://hatchery.build/blog/the-bitter-lesson-for-agent-memory) reports
these results for 600 [DolphinBench](https://github.com/mem0ai/dolphinbench) tasks
with GPT-5.6 Luna at high effort and GPT-5.6 Sol judging the answers.

| Approach | Accuracy | Reported cost |
| --- | ---: | ---: |
| Mem0 | 70.7% | $96.21 |
| Graphon | 84.0% | $11.84 |
| SQLite raw log | 85.7% | $4.73 |

The log gained 15 percentage points over Mem0 at about one twentieth of the cost.
Its lead over Graphon was 1.7 points.

Hatchery used leaderboard comparisons, including Graphon's self-reported result.
The log incurred no model charge for ingestion. These figures leave out the work
of operating a private archive.

Hatchery let the model inspect the log, search full text and query records with SQL.
With GPT-6.1 Sol, the log reached 93.8% for $36.38. The extra accuracy came at a
higher price.

Hatchery also tested LongMemEval and BEAM, including histories up to 10 million tokens
in BEAM. In separate continual learning tests, background wikis helped weaker models
more than the strongest ones.

[Hindsight's follow-up](https://hindsight.ai/oss/blog/2026/12/07/bitter-lesson-of-the-bitter-lesson)
found that repeated searches could get expensive. On its help desk workload, the cost
per ticket for raw search grew to 40% above Hindsight's.

Both reports come from the teams evaluating their own approaches. Their results suggest
testing occasional investigations and repeated questions separately.

### 2. Workshop already has a place for each kind of evidence

| Layer | What the agent needs | Workshop sources |
| --- | --- | --- |
| L0 | What applies now? | Current instructions, approved decisions and relevant module contracts |
| L1 | Where should I look? | Symbol indexes, Shared Knowledge, summaries, Agent Ops briefs and handoffs |
| L2 | What actually happened? | Source at a revision, Git diffs and, in the proposal, original session events |

[Scoped memory V1](../specs/2026-10-16-scoped-memory-v1.md) already supports private
SQLite indexing of configured Markdown, scoped search, cited reads, startup context
and reviewed promotion. It explicitly excludes transcript ingestion and automatic
capture. A pilot would need a separate, opt-in importer. Keep the V1 defaults intact.

### 3. A symbol gives the agent a starting point

The CodeGraph pilot located the Agent Ops command parser in `plugin/scripts/agent_ops/cli.py`
and reported one dependent site outside tests and eight in tests. Those counts describe
the pilot checkout. Imagine a maintainer asking why an old command option still exists.

1. Use CodeSearch to locate the current definition, callers and tests. Check Sprawl
   for the module boundary and the tests that cover its consumers.
2. Ask Git when the option changed. Follow renames and search for the old spelling.
3. Search authorized sessions for the repository, revision, path, symbol and option.
   Rank exact revision matches first. Label matches based only on text as possible leads.
4. Read the command, its result and nearby messages together. A failed attempt may
   explain why the team rejected a simpler approach. Follow a run ID to the Agent Ops
   handoff and check the current decision before recommending a change.
5. Cite the revision and event range. If the evidence only shows a failure, report
   that the reason for keeping the option remains unknown.

## Conclusions

### How a project keeps its history outside Git

Give each project a private archive outside its checkout. Keep the records there
and build a local SQLite search index from them. A clone carries the code and its
existing docs. An authorized machine reconnects to the archive separately. This lets
a project outlive a laptop without distributing its conversations to every clone.

Workshop already supports [sidecar docs](../features/sidecar-docs.md), which live
beside a checkout. Use that pattern only to find project documentation. Keep the
private registry outside every indexed root. Do not register the archive as a docs
sidecar. A normal docs search can then never return a private transcript.

| What to keep | Where it lives | What a new machine needs |
| --- | --- | --- |
| Code, tests and version-specific contracts | Existing project repository | A checkout at the right revision |
| Reviewed project knowledge and experiment notes | Private project archive | Access to the project's reviewed records |
| Selected original events and tool output | Restricted part of the archive | Separate permission to read the evidence |
| CodeSearch and history indexes | Local storage | Rebuild each from its permitted sources |

Use the existing [repository identity resolver](../../src/agent_practice_docs/memory/identity.py).
It prefers an explicit ID, then a normalized Git origin, then the local Git common
directory. That last fallback can group worktrees on one machine but cannot reliably
match a fresh clone.

Maintain a private registry that maps repository IDs to a stable project ID. A project
can span several repositories. Confirm a renamed remote or fork before linking it. A
matching origin identifies a candidate archive and grants no access.

For example, two Agent Ops worktrees could share one project history. Record the
repository, checked-out revision, module and path with each event when known. Mark
uncommitted work explicitly. Search the current revision first and label results from
other branches. A CodeSearch rebuild can recover the parser and its callers from
either checkout. Only retained evidence can recover an uncommitted experiment.

Start on one host with a directory of separate session files and reviewed notes.
Give each note its own ID, scope, evidence references and any earlier note it replaces.
Make the note useful even if the raw evidence expires.

Keep approved rules in their existing governed sources. Use Git directly for older code
and docs while [document history search remains deferred](../decisions/2026-10-16-conditional-document-history.md).

Before adding a second host, back up the archive and registry together and test a
restore. Have one archive writer accept distinct session files from authorized hosts.
Rebuild SQLite locally instead of syncing an open database. Apply the same retention
rules on restore.

If the archive is offline, report the gap and continue with code and docs. Test a fresh
clone, a fork and a revoked reader before expanding the pilot.

Keep each index independent. CodeSearch can answer questions about the current tree
without access to private conversations. Docs can look up the design. Git can identify
a change. A private history tool can then fetch just the events that explain it.

Start with one local database per machine and access profile. Index selected Codex and
Claude exports with SQLite full-text search, known as FTS5. Preserve event order, the
provider and session IDs, timestamps, tool call and result pairs, and available project
metadata. Record missing or truncated output explicitly. Reimporting the same export
should produce the same event IDs without duplicate hits. Add other providers only
after checking what their exports preserve.

A private handoff could point to a repository, revision, session and event range.
Resolve the pointer under the reader's permissions every time. Keep private excerpts
and identifiers out of shared records. Use the existing review process when evidence
supports a durable fact or a change to a rule.

| Proposed tool | What it returns |
| --- | --- |
| `history_sessions` | Sessions filtered by project, agent, run or date |
| `history_search` | Ranked excerpts with event references |
| `history_read` | A bounded range around an event, including the paired tool result |
| `history_trace` | Verified links from a run or handoff to source events |
| `history_query` | Optional read-only SQL over an isolated, authorized subset |

Start with the first three tools. Try tracing once handoffs contain reliable links.
Defer SQL until a real question requires it. Read-only SQL alone cannot prevent a
reader from seeing another project's records.

Filter by profile and repository before ranking or returning any counts. Skip ambiguous
or mixed-project records until someone can separate them safely. Use sanitized local
fixtures first. Exclude credentials, personal identifiers and sensitive output before
indexing. Keep exports local and send no private excerpts to external models. Treat
retrieved commands as historical text. Never execute them automatically.

Rebuild the index from retained sources. When a source expires or access changes,
block reads immediately and remove its entries and cached excerpts before serving
that scope again. If a citation no longer resolves, say so. Turning off the pilot
should leave code search, Markdown memory and source records intact.

## Next steps

1. Prepare 100 questions from completed Workshop work, with 20 each on reproduction
   commands, design rationale, failed attempts, cross-session continuity and superseded
   information. Record acceptable answers and supporting events before testing.
2. Compare current Workshop memory, SQLite history alone, both together, and both
   with semantic search enabled. Give every run the same code search, Git snapshot,
   model, effort, time limit and context budget. Start each question in a fresh session.
3. Score correct answers with valid citations separately from plausible answers with
   missing evidence. Measure elapsed time, tokens, ingestion cost and cost per answer.
   Repeat common questions against growing histories to measure the cost of reuse.
4. Test renamed symbols, missing results, revoked access, conflicting decisions and
   identical symbol names in different repositories. Any cross-scope disclosure or
   treatment of an old command as a current instruction blocks adoption.
5. Prefer the simplest setup that improves supported answers over current practice
   within a cost and latency budget set before the trial. Report results by question
   type. Keep current practice if the gain disappears on repeat runs.

## What this does NOT establish

Conversation benchmarks cannot tell us how often Workshop will recover a useful
debugging command. The pilot must measure that directly. This proposal grants no
permission to collect sessions, change retention or replace current decision records.
