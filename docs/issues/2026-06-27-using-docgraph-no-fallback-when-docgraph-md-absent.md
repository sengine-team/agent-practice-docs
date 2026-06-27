---
Status: active
Owner: docgraph
Created: 2026-06-27
Last verified: 2026-06-27
Kind: issue
Level: I1
---

# `using-docgraph` silently no-ops its rule-loading steps when `DOCGRAPH.md` is absent, leaving no pointer to where the rules actually live

## Agent Index

- **Kind:** issue
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-06-27
- **Resolution:** Open
- **Severity:** Medium — fails silently; the agent proceeds with no rule source and no redirect
- **Affected version:** docgraph 0.5.4; `skills/using-docgraph/SKILL.md` at commit 9dea061
- **Read when:** an agent did docgraph/`.md`-authoring work in a repo that has `docgraph.toml` but no `DOCGRAPH.md` (notably this repo, docgraph-mcp), or you're deciding whether `using-docgraph` needs an absent-`DOCGRAPH.md` fallback.
- **Search terms:** DOCGRAPH.md missing, using-docgraph no-op, authoring rule source, docgraph.toml fallback, AGENTS.md delegation, scaffold DOCGRAPH_STUB, context-init, dogfooding gap.
- **Relates to:** [issues README](README.md); the `using-docgraph` skill (`skills/using-docgraph/SKILL.md`).

## Summary

The `using-docgraph` skill is `DOCGRAPH.md`-centric: it tells the agent to "apply
`DOCGRAPH.md`'s 'Authoring docs' rule" before editing any `.md`
(`SKILL.md:10`) and to "Read `DOCGRAPH.md` when it exists" as task step 1
(`SKILL.md:18`). **This repo has no `DOCGRAPH.md`** — only `docgraph.toml`. So both
steps silently no-op, and nothing in the skill redirects the agent to the file
that actually carries the rules here (`docgraph.toml` plus the delegating host
file, `AGENTS.md`/`CLAUDE.md`, plus `docs/issues/README.md` + `TEMPLATE.md` for
authoring conventions). The contradiction: docgraph ships a scaffold that
*generates* `DOCGRAPH.md` (`scaffold.py:176`, `DOCGRAPH_STUB`), yet the docgraph
source repo itself was never scaffolded with one — a dogfooding gap that makes its
own entrypoint skill degrade silently.

## Impact

- Silent: an agent following the skill in this repo gets no error, just an empty
  step, and may author/inspect docs without ever loading the authoring rules.
- Concretely observed: the rules being unreachable contributed to an agent reading
  for a (non-existent) `DOCGRAPH.md` with `cat` in an exploratory one-liner instead
  of consulting the real rule source — the docs gap, not the `cat` itself, is this
  issue (the `cat`-vs-`Read` choice is a separate harness-adherence lapse).
- Affects any docgraph-governed repo that has `docgraph.toml` but no `DOCGRAPH.md`.

## Environment / versions

```
repo: docgraph-mcp @ 9dea061 (branch feat/check-incremental-build)
docgraph: 0.5.4
docgraph.toml: present (mode = "git", convention = "agent-index", roots = ["."])
DOCGRAPH.md: ABSENT at repo root
skill: skills/using-docgraph/SKILL.md
```

## Evidence — reproduction & diagnosis

### 1. The skill depends on `DOCGRAPH.md`; the repo has none
```
$ grep -n "DOCGRAPH.md" skills/using-docgraph/SKILL.md
10:**Before creating or editing any `.md` file**, apply `DOCGRAPH.md`'s "Authoring ...
18:1. Find the repo root. Read `DOCGRAPH.md` when it exists.
19:2. Treat `DOCGRAPH.md` as the shared source of docgraph workflow rules. ...
28:If `DOCGRAPH.md` is absent but `docgraph.toml` exists, use `docgraph context-init` ...

$ ls DOCGRAPH.md
ls: cannot access 'DOCGRAPH.md': No such file or directory   # only docgraph.toml exists
```
Steps 1–2 and the line-10 authoring rule reference a file that is not here. The
only absent-case guidance (line 28) is gated on "when the user asked to bootstrap"
— it does not fire for ordinary authoring work, so nothing points to the rule
source on a normal run.

### 2. docgraph ships a scaffold that would have created it
```
$ grep -n "DOCGRAPH.md\|DOCGRAPH_STUB" src/docgraph/scaffold.py
48:# DOCGRAPH.md — shared docgraph rules
176:        "DOCGRAPH.md": DOCGRAPH_STUB,
```
`context-init`/scaffold emits a `DOCGRAPH.md` for governed repos. The docgraph
source repo predates (or skipped) that scaffold and instead delegates rules via
`AGENTS.md`/`CLAUDE.md` + `docgraph.toml`, so the skill's `DOCGRAPH.md` path was
never satisfied here.

## Root-cause hypotheses (ranked)

1. **(Most likely) Skill assumes `DOCGRAPH.md` always exists; absent-case path is
   under-specified.** Line 28 handles only the "user asked to bootstrap" case, not
   "proceed using the actual rule source." Confirmed by reading the skill: there is
   no "if absent, read `docgraph.toml` + the delegating host file (`AGENTS.md`/
   `CLAUDE.md`) + `docs/issues/README.md`/`TEMPLATE.md`" fallback.
2. **This repo's own context was never scaffolded with `DOCGRAPH.md`.** A
   dogfooding gap; fixable independently of the skill by generating one.

## Defects to fix

1. **(Primary) `using-docgraph` has no absent-`DOCGRAPH.md` fallback for rule
   loading.** When `DOCGRAPH.md` is missing, the skill should explicitly fall back
   to `docgraph.toml` + the delegating host file (`AGENTS.md`/`CLAUDE.md`/`CODEX.md`)
   for workflow rules, and to `docs/issues/README.md` + `TEMPLATE.md` (and the
   `docs/context/` set) for authoring conventions — rather than no-op.
2. **The docgraph-mcp repo lacks a root `DOCGRAPH.md`** despite shipping a scaffold
   that generates one.

## Recommended next steps

1. Decide the fix shape (skill-level vs repo-level — they are not mutually
   exclusive): amend `skills/using-docgraph/SKILL.md` so steps 1–2 and the line-10
   authoring rule degrade to the real rule source when `DOCGRAPH.md` is absent.
2. Optionally generate `DOCGRAPH.md` for this repo (`docgraph context-init`) so the
   skill's existing steps resolve here and the source repo dogfoods its own scaffold.

## What is NOT broken (to scope the fix)

- `docgraph.toml` is present and valid; retrieval, `check`, and indexing work.
- The authoring conventions themselves exist and are discoverable —
  `docs/issues/README.md`, `docs/issues/TEMPLATE.md`, and the `docs/context/` set —
  they are just not pointed to when `DOCGRAPH.md` is absent.
- The `cat`-vs-`Read()` tool choice is a harness-adherence lapse, not a docs/skill
  defect; no doc change would have prevented it.

## Resolution

_Open._ When fixed: set frontmatter + Agent Index `Status: retired`, link the
resolving commit/skill change here, move the README pointer to "Resolved", and
route the retirement through `doc-retirer`.
