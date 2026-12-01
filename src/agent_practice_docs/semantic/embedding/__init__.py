"""Produce embeddings: ask the shared daemon, or load the model in this process.

``embed`` is the embedding API every caller uses, and the daemon process runs the same module
in-process. ``server`` is that daemon's socket server. It reaches the daemon through
``semantic.daemon_client``.
"""
