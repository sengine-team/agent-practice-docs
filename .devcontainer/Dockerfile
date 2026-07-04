# docgraph-mcp: queryable graph + lexical/semantic search over a repo's markdown
# (CLI + MCP server), split out of the old agentic-docs-maintainer container into its OWN
# isolated container. On the shared CUDA dev-base image (built from
# /mnt/workspace/workspaces/dev-base — run its build.sh first).
#
# WHY dev-base-cuda (not the lean dev-base): docgraph's default install is the
# `[semantic]` extra (sentence-transformers + torch + the bge-m3 embedding
# model) — install.sh installs `.[semantic]` and pre-warms torch/bge-m3. Keeping
# CUDA available lets semantic indexing/queries use the GPU. GPU is OPTIONAL —
# see "hostRequirements": {"gpu": "optional"} in devcontainer.json; the container
# runs fine CPU-only. torch/sentence-transformers install via uv at project
# setup (uv sync --extra semantic), not baked into the image.
FROM dev-base-cuda:bookworm

# No profile-specific apt packages: core deps (mcp/typer/markdown-it) and the
# [semantic] extra (torch/sentence-transformers/sqlite-vec) are all uv-managed
# wheels; dev-base-cuda already ships node/uv/mise/ripgrep/tmux/ttyd + the CUDA
# 12.6 runtime + cuDNN 9. Add packages here only if a heavier feature ever needs
# a system library.
