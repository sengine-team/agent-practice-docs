"""Prepare an edit session for a document and verify the edited copy against it.

``session`` writes the session folder and checks the edited candidate; ``brief``,
``integrity``, ``links`` and ``transfer`` are its steps. They build on
``writing.check``, ``writing.scan`` and ``writing.standard``; nothing below them
imports this package.
"""
