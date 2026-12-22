# Search Architecture

## Agent Index
- **Kind:** architecture
- **Status:** active

Full-text search is implemented with SQLite FTS5 using BM25 ranking.
Queries are filtered by lifecycle status. The search layer sits atop the
graph indexer and returns scored document paths.
