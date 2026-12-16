---
Kind: feature
Status: active
Last verified: 2026-12-15
Actors: [human, llm]
Surfaces: [cli]
---

# Create and index a feature

## Agent Index

- **Kind:** feature
- **Status:** active
- **Last verified:** 2026-12-15
- **Read when:** You need to create a draft feature and make it searchable.

## Sub-features

- `feat.new-draft` (human, llm / cli) creates an undated feature file.
- `feat.refresh-index` (human, llm / cli) rebuilds the graph after staging Markdown.

## How to get to it

Start in the empty Git repository from the [verification skill](../../.agents/skills/verify-app/SKILL.md).

## Driving it

1. Run `agent-practice-docs new feature lantern --status draft`. Look for `docs/features/lantern.md` in the output. Open the file. Confirm its title is Lantern and its status is draft.
2. Create a second document that links to Lantern, stage both files and commit the fixture. The lifecycle checks use this commit as their starting point.

   ```bash
   printf '# Catalog\n\n[Lantern](docs/features/lantern.md)\n' >README.md
   git add README.md docs/features/lantern.md
   git -c user.name=Verifier -c user.email=verifier@localhost -c core.hooksPath=/dev/null commit -qm Fixture
   ```

3. Run `agent-practice-docs reindex`. Expect two nodes, a positive edge count and a rebuild timestamp.

## Gotchas

Use a fresh fixture for each run. Run `context-init --repo .` at the Git
work-tree root. A Git subdirectory fails and the error names the root.
Use `--allow-non-git` for an intentional bootstrap outside Git, or
[initialize a sidecar](sidecar-docs.md) to keep docs beside the checkout. The scaffold command refuses to overwrite an existing file. Stage new Markdown before indexing a repository that excludes untracked files.
