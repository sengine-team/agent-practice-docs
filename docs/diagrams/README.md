---
kind: architecture
status: active
last_verified: 2026-12-01
---

# Agent Practice Docs diagrams

Each picture here has its editable PlantUML source beside its rendered SVG. The
[engine architecture](../architecture/agent-practice-docs-engine.md) embeds and explains all
but the machine settings picture, which
[Retrieval & semantic stack](../architecture/retrieval-semantic.md) embeds.

| Picture | Zoom | Links to |
|---|---|---|
| [context.svg](context.svg) from [context.puml](context.puml) | C4 system context: the developer, Claude Code, Codex, the Git repository and Hugging Face Hub around the system | [container.svg](container.svg) |
| [container.svg](container.svg) from [container.puml](container.puml) | C4 containers: the CLI, the MCP server, the embedding daemon, the document index, the memory state and the machine settings | [context.svg](context.svg) |
| [semantic-search-sequence.svg](semantic-search-sequence.svg) from [semantic-search-sequence.puml](semantic-search-sequence.puml) | Dynamic: one semantic search through the shared embedding daemon, with the lexical fallback | none |
| [package-layers.svg](package-layers.svg) from [package-layers.puml](package-layers.puml) | Code: every package charter by layer, and what each may import | none |
| [script-charters.svg](script-charters.svg) from [script-charters.puml](script-charters.puml) | Code: the charters outside the package and the package charters they may import | none |
| [machine-semantic-settings.svg](machine-semantic-settings.svg) from [machine-semantic-settings.puml](machine-semantic-settings.puml) | Components: how one settings owner feeds the client side and the daemon side | none |

[names.puml](names.puml) records the label for each thing the C4 pictures draw.

## Render the pictures again

Install [PlantUML](https://plantuml.com/download) with Graphviz; the C4 pictures use its
bundled C4 library. Run it from this folder after editing a source, so the includes resolve:

```bash
plantuml -tsvg context.puml container.puml package-layers.puml script-charters.puml \
  semantic-search-sequence.puml machine-semantic-settings.puml
```

Then make sure each SVG ends with a newline; the `end-of-file-fixer` pre-commit hook fails
otherwise. PlantUML drops a tilde (`~`) from labels. Write it as `<U+007E>`.

## Agent Index

- **Read when:** you need an architecture picture of Agent Practice Docs, or you edit one.
- **Search terms:** diagrams, PlantUML, C4 context, container view, package layers, sequence
  diagram, embedding daemon
