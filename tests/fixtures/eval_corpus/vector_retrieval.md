# Dense Vector Retrieval

## Agent Index
- **Kind:** spec
- **Status:** active

Semantic search uses a bi-encoder model (bge-m3) to produce 1024-dimensional
dense embeddings. Chunks are stored in a sqlite-vec virtual table and
retrieved with k-nearest-neighbour queries using cosine distance.
