"""Check one document in its repository and build the check payload.

These modules add what a scan alone cannot see: the headings other files link to,
the written paths that resolve, the repo's config, and the CLI and MCP payloads.
They build on ``writing.scan`` and ``writing.standard`` and never import
``writing.edit``. ``contract`` and ``render`` import only ``writing.scan`` and
``core.type_defs``, so the writing-docs plugin's fallback copies them too.
"""
