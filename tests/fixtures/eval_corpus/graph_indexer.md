# Graph Indexer Design

## Agent Index
- **Kind:** architecture
- **Status:** active

The indexer traverses the markdown tree and emits a directed graph of
document nodes and typed edges. Nodes carry kind, status, level, and
provenance. Edges record link resolution status and anchor validity.
