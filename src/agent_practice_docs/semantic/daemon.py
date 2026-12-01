"""Entry point for the embedding daemon: ``python -m agent_practice_docs.semantic.daemon serve``.

A thin entry module kept at this path because installed hosts, an owner container and the
recorded daemon command line all name it. It is the one allowed compatibility shim for the
daemon; the server itself lives in ``semantic.embedding.server``. ``daemon_files`` records
this file's path as the daemon source, so it must stay here.
"""

from __future__ import annotations

from agent_practice_docs.semantic.embedding.server import main

__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())
