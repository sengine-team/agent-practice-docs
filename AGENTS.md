---
kind: process
status: active
last_verified: 2026-11-29
---

# Working on Agentic Docs

Read [DOCGRAPH.md](DOCGRAPH.md) before retrieving or editing repository
documentation. It links to the maintained current state, intent, and decision
records. Follow those links when you need project context.

<!-- >>> repo-setup:repo-facts sha256:106bcd58a83b7eac0508aa72938398c24d15eb049eca2ed75f377db58a419427 -->
## Source and user documentation

Agentic Docs is a Python 3.13+ CLI and MCP server. Source lives in
[`src/docgraph/`](src/docgraph/) and tests live in [`tests/`](tests/).
The [README](README.md) has the quick start. Use the
[user manual](docs/user-manual.md) for CLI, configuration, and MCP usage.
<!-- <<< repo-setup:repo-facts -->

<!-- >>> repo-setup:commands-and-gates sha256:63e11852d7f53d67147595b2da92309645efb24504af9eecf9e31a707420323e -->
## Project checks

Run `make ci` for the full project gate. For Python changes, see
[the Python conventions](.python-conventions.md) for the focused lint,
format, type, and test commands.
<!-- <<< repo-setup:commands-and-gates -->

<!-- >>> repo-setup:writing-and-review sha256:dbd3ccc2ad1cc08b26cabdea389cfc0a67bda62e6ee56607d7858b56a955a7e2 -->
## Writing and review

Use the `writing-python` skill for Python changes. Use `write-readably`
for new durable prose and `edit-for-readability` to polish existing prose.
For adversarial review, follow the consuming plugin's review policy.
<!-- <<< repo-setup:writing-and-review -->
