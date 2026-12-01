"""Scan one Markdown document for readability flags, with no repository needed.

The modules here split a document into editable prose and protected regions, apply
the readability rules, and read revision and name references. They import only
``agent_practice_docs.core.type_defs`` and each other, because
``scripts/sync_writing_fallback.py`` copies them into the standalone writing-docs
plugin, which runs without this package.
"""
