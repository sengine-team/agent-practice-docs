"""Reach, start, stop and report the shared embedding daemon from a client process.

Runs in every CLI and MCP process. It never imports the model or the daemon's server, which
live in ``semantic.embedding``.
"""
