---
kind: process
status: active
last_verified: 2026-11-29
---

# Working on Agent Practice Docs

Read [AGENT-PRACTICE-DOCS.md](AGENT-PRACTICE-DOCS.md) before retrieving or editing repository
documentation. It links to the maintained current state, intent, and decision
records. Follow those links when you need project context.

<!-- >>> repo-setup:repo-facts sha256:ed34646f7a6398b5904e8a9c7a4008f1e117ec109e02ecb48840fc1f2f391247 -->
## Source and user documentation

Agent Practice Docs is a Python 3.13+ CLI and MCP server. Source lives in
[`src/agent_practice_docs/`](src/agent_practice_docs/) and tests live in [`tests/`](tests/).
The [README](README.md) has the quick start. Use the
[user manual](docs/user-manual.md) for CLI, configuration, and MCP usage.
<!-- <<< repo-setup:repo-facts -->

<!-- >>> repo-setup:commands-and-gates sha256:63e11852d7f53d67147595b2da92309645efb24504af9eecf9e31a707420323e -->
## Project checks

Run `just ci` for the full project gate; `just ci-core` is the part CI runs. `just --list` shows
the other recipes. The justfile holds every command, and `make <target>` still forwards to the
just recipe of the same name (`make ci` runs `just ci-core`, `make install` runs `just install-local`);
set `BUILD_SCRATCH_ROOT` in an untracked `.env.just` to send test temp files to a scratch disk. For Python changes, see
[the Python conventions](.python-conventions.md) for the focused lint,
format, type, and test commands.
<!-- <<< repo-setup:commands-and-gates -->

<!-- >>> repo-setup:writing-and-review sha256:dbd3ccc2ad1cc08b26cabdea389cfc0a67bda62e6ee56607d7858b56a955a7e2 -->
## Writing and review

Use the `writing-python` skill for Python changes. Use `write-readably`
for new durable prose and `edit-for-readability` to polish existing prose.
For adversarial review, follow the consuming plugin's review policy.
<!-- <<< repo-setup:writing-and-review -->
