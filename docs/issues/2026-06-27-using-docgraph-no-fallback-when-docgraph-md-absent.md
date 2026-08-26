---
Status: retired
Owner: docgraph
Created: 2026-06-27
Last verified: 2026-08-26
Kind: issue
Level: I1
---

# `using-docgraph` silently no-ops its rule-loading steps when `DOCGRAPH.md` is absent, leaving no pointer to where the rules actually live

## Agent Index

- **Kind:** issue
- **Status:** retired
- **Level:** I1
- **Last verified:** 2026-08-26
- **Resolution:** Resolved
- **Severity:** Medium — fails silently; the agent proceeds with no rule source and no redirect
- **Affected version:** docgraph 0.5.4; `skills/using-docgraph/SKILL.md` at commit 9dea061
- **Read when:** an agent did docgraph/`.md`-authoring work in a repo that has `docgraph.toml` but no `DOCGRAPH.md`, or you're deciding whether `using-docgraph` needs an absent-`DOCGRAPH.md` fallback.
- **Search terms:** DOCGRAPH.md missing, using-docgraph no-op, authoring rule source, docgraph.toml fallback, AGENTS.md delegation, scaffold DOCGRAPH_STUB, context-init, dogfooding gap.
- **Relates to:** [issues README](README.md); the `using-docgraph` skill (`skills/using-docgraph/SKILL.md`).

## Summary

The `using-docgraph` skill is `DOCGRAPH.md`-centric: it tells the agent to "apply
`DOCGRAPH.md`'s 'Authoring docs' rule" before editing any `.md`
(`SKILL.md:10`) and to "Read `DOCGRAPH.md` when it exists" as task step 1
(`SKILL.md:18`). In a repo that has no `DOCGRAPH.md`, both steps silently no-op,
and nothing in the skill redirects the agent to the files that actually carry the
rules there (`docgraph.toml` plus the delegating host file, `AGENTS.md`/`CLAUDE.md`,
plus `docs/issues/README.md` + `TEMPLATE.md` for authoring conventions).

> **Corrected 2026-08-26.** This issue originally asserted that docgraph-mcp itself
> has no `DOCGRAPH.md` and called that a dogfooding gap against the scaffold at
> `scaffold.py:176` (`DOCGRAPH_STUB`). That is false. `/workspaces/docgraph-mcp/DOCGRAPH.md`
> was added in commit `a12a497` on 2026-06-25, two days before `9dea061`, the commit
> this issue cites as its environment. The original evidence was most likely collected
> in a worktree that lacked the file. The skill defect below is real regardless, because
> it describes what `using-docgraph` does in any governed repo that has `docgraph.toml`
> and no `DOCGRAPH.md`.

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
DOCGRAPH.md: recorded as ABSENT at repo root -- CORRECTED 2026-08-26: present since a12a497
skill: skills/using-docgraph/SKILL.md
```

## Evidence

### 1. The skill depends on `DOCGRAPH.md` (repo-absence claim corrected)
```
$ grep -n "DOCGRAPH.md" skills/using-docgraph/SKILL.md
10:**Before creating or editing any `.md` file**, apply `DOCGRAPH.md`'s "Authoring ...
18:1. Find the repo root. Read `DOCGRAPH.md` when it exists.
19:2. Treat `DOCGRAPH.md` as the shared source of docgraph workflow rules. ...
28:If `DOCGRAPH.md` is absent but `docgraph.toml` exists, use `docgraph context-init` ...

$ ls DOCGRAPH.md
ls: cannot access 'DOCGRAPH.md': No such file or directory   # only docgraph.toml exists
```

**The `ls` line above is wrong and is kept only as the original observation.** Rerun
on 2026-08-26:

```
$ git log --oneline --follow -- DOCGRAPH.md | tail -1
a12a497 feat: bootstrap docgraph context workflow      # 2026-06-25, before 9dea061
```

The grep output stands: steps 1–2 and the line-10 authoring rule all key on
`DOCGRAPH.md`. The only absent-case guidance (line 28) is gated on "when the user
asked to bootstrap" — it does not fire for ordinary authoring work, so in a repo
without the file nothing points to the rule source on a normal run.

### 2. docgraph ships a scaffold that would have created it
```
$ grep -n "DOCGRAPH.md\|DOCGRAPH_STUB" src/docgraph/scaffold.py
48:# DOCGRAPH.md — shared docgraph rules
176:        "DOCGRAPH.md": DOCGRAPH_STUB,
```
`context-init`/scaffold emits a `DOCGRAPH.md` for governed repos. **Corrected
2026-08-26:** the original text here claimed the docgraph source repo predates or
skipped that scaffold and so never satisfied the skill's `DOCGRAPH.md` path. It does
satisfy it, and has since `a12a497`. This evidence bears only on repos that were never
scaffolded.

## Root-cause hypotheses

1. **(Most likely) Skill assumes `DOCGRAPH.md` always exists; absent-case path is
   under-specified.** Line 28 handles only the "user asked to bootstrap" case, not
   "proceed using the actual rule source." Confirmed by reading the skill: there is
   no "if absent, read `docgraph.toml` + the delegating host file (`AGENTS.md`/
   `CLAUDE.md`) + `docs/issues/README.md`/`TEMPLATE.md`" fallback.
2. ~~**This repo's own context was never scaffolded with `DOCGRAPH.md`.** A
   dogfooding gap; fixable independently of the skill by generating one.~~
   **Withdrawn 2026-08-26** — the file has been present since `a12a497`. Only
   hypothesis 1 stands, and it is the confirmed cause.

## Defects to fix

1. **(Primary) `using-docgraph` has no absent-`DOCGRAPH.md` fallback for rule
   loading.** When `DOCGRAPH.md` is missing, the skill should explicitly fall back
   to `docgraph.toml` + the delegating host file (`AGENTS.md`/`CLAUDE.md`/`CODEX.md`)
   for workflow rules, and to `docs/issues/README.md` + `TEMPLATE.md` (and the
   `docs/context/` set) for authoring conventions — rather than no-op.
2. ~~**The docgraph-mcp repo lacks a root `DOCGRAPH.md`** despite shipping a scaffold
   that generates one.~~ **Withdrawn 2026-08-26** — not a defect; the file exists.

## Next steps

1. Decide the fix shape (skill-level vs repo-level — they are not mutually
   exclusive): amend `skills/using-docgraph/SKILL.md` so steps 1–2 and the line-10
   authoring rule degrade to the real rule source when `DOCGRAPH.md` is absent.
2. ~~Optionally generate `DOCGRAPH.md` for this repo (`docgraph context-init`) so the
   skill's existing steps resolve here and the source repo dogfoods its own scaffold.~~
   **Withdrawn 2026-08-26** — nothing to generate; the file is already there.

## What is NOT broken (to scope the fix)

- `docgraph.toml` is present and valid; retrieval, `check`, and indexing work.
- The authoring conventions themselves exist and are discoverable —
  `docs/issues/README.md`, `docs/issues/TEMPLATE.md`, and the `docs/context/` set —
  they are just not pointed to when `DOCGRAPH.md` is absent.
- The `cat`-vs-`Read()` tool choice is a harness-adherence lapse, not a docs/skill
  defect; no doc change would have prevented it.

## Resolution

_Resolved 2026-08-26 in commit `5ee0c8b`._

`skills/using-docgraph/SKILL.md` no longer no-ops when `DOCGRAPH.md` is absent. It
degrades to `docgraph.toml` plus whichever of `AGENTS.md`, `CLAUDE.md`, or `CODEX.md`
delegates to it for workflow rules, and to `docs/issues/README.md` and
`docs/issues/TEMPLATE.md` for authoring shape. `context-init` is now scoped to the
bootstrap and repair case, so it no longer stands in for ordinary rule loading.

`test_using_docgraph_states_absent_docgraph_md_fallback` in `tests/test_skills_present.py`
pins the fallback.

Defect 2 was withdrawn rather than fixed: this repo has had a root `DOCGRAPH.md` since
commit `a12a497` on 2026-06-25, so there was never anything to generate. See the
correction in the Summary.
