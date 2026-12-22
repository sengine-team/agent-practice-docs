"""Expected MCP tools, first part: memory, search, show, graph, status and doctor_md.

``test_interface_inventory`` joins this list with ``inventory_mcp_maintenance_tools``; together
they list every MCP tool in tool-listing order.
"""

from __future__ import annotations

from typing import Any

# name -> (description, input schema), in tool-listing order.
EXPECTED_MCP_READ_TOOLS: list[tuple[str, str, dict[str, Any]]] = [
    (
        "agent_practice_docs_memory_status",
        "Report private memory index metadata without scanning sources or loading a model.",
        {
            "properties": {
                "config": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Config",
                },
                "profile": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Profile",
                },
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
            },
            "title": "agent_practice_docs_memory_statusArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_memory_reindex",
        "Reindex explicitly configured private Markdown memory sources.",
        {
            "properties": {
                "config": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Config",
                },
                "profile": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Profile",
                },
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
            },
            "title": "agent_practice_docs_memory_reindexArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_memory_search",
        "Search private memory in the selected user/repository namespace.",
        {
            "properties": {
                "config": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Config",
                },
                "limit": {"default": 10, "title": "Limit", "type": "integer"},
                "profile": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Profile",
                },
                "query": {"title": "Query", "type": "string"},
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "repo_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo Id",
                },
                "scope": {"default": "repo", "title": "Scope", "type": "string"},
            },
            "required": ["query"],
            "title": "agent_practice_docs_memory_searchArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_memory_show",
        "Return an original private memory body only within the selected namespace.",
        {
            "properties": {
                "config": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Config",
                },
                "entry_id": {"title": "Entry Id", "type": "string"},
                "profile": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Profile",
                },
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "repo_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo Id",
                },
                "scope": {"default": "repo", "title": "Scope", "type": "string"},
            },
            "required": ["entry_id"],
            "title": "agent_practice_docs_memory_showArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_memory_wakeup",
        "Build a bounded, cited private-memory wakeup packet without a model.",
        {
            "properties": {
                "config": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Config",
                },
                "limit": {"default": 8, "title": "Limit", "type": "integer"},
                "max_characters": {"default": 6000, "title": "Max Characters", "type": "integer"},
                "profile": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Profile",
                },
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "repo_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo Id",
                },
                "scope": {"default": "repo", "title": "Scope", "type": "string"},
            },
            "title": "agent_practice_docs_memory_wakeupArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_memory_promote_plan",
        "Create a read-only, evidence-bound private-memory promotion plan.",
        {
            "properties": {
                "config": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Config",
                },
                "profile": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Profile",
                },
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "request_json": {"title": "Request Json", "type": "string"},
            },
            "required": ["request_json"],
            "title": "agent_practice_docs_memory_promote_planArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_memory_promote_apply",
        "Publish a revalidated promotion plan using its exact confirmation digest.",
        {
            "properties": {
                "config": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Config",
                },
                "confirmation_digest": {"title": "Confirmation Digest", "type": "string"},
                "plan_json": {"title": "Plan Json", "type": "string"},
                "profile": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Profile",
                },
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
            },
            "required": ["plan_json", "confirmation_digest"],
            "title": "agent_practice_docs_memory_promote_applyArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_search",
        'Lifecycle-aware search over the repo\'s markdown.\n\n``compact`` drops the snippet; ``agent_index`` adds the Agent Index map\n+ headings instead of prose. ``max_snippet_chars`` caps the snippet\nwindow (snippet view only; 0 = unlimited). Returns an envelope of\n``{"retrieval": {"backend", "degraded", "degraded_reason?"}, "results": [...]}``.\nHealthy retrieval has ``degraded: false`` and omits ``degraded_reason``. A fallback has\n``degraded: true`` with a concrete reason.\n``refresh_incomplete: true`` means the current lexical refresh could not\nfinish before the request deadline; its empty ``results`` are not proof\nthat no matching document exists, so callers should retry.\n',
        {
            "$defs": {
                "Kind": {
                    "enum": [
                        "architecture",
                        "feature",
                        "spec",
                        "plan",
                        "process",
                        "research",
                        "runbook",
                        "issue",
                        "decision",
                        "archive",
                    ],
                    "title": "Kind",
                    "type": "string",
                },
                "Level": {
                    "enum": ["I0", "I1", "I2", "C1", "C2"],
                    "title": "Level",
                    "type": "string",
                },
                "Status": {
                    "enum": [
                        "active",
                        "draft",
                        "partial",
                        "built",
                        "implemented",
                        "stale",
                        "retired",
                        "superseded",
                        "abandoned",
                    ],
                    "title": "Status",
                    "type": "string",
                },
            },
            "properties": {
                "audiences": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "title": "Audiences",
                },
                "kinds": {
                    "anyOf": [
                        {"items": {"$ref": "#/$defs/Kind"}, "type": "array"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "title": "Kinds",
                },
                "levels": {
                    "anyOf": [
                        {"items": {"$ref": "#/$defs/Level"}, "type": "array"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "title": "Levels",
                },
                "limit": {"default": 10, "title": "Limit", "type": "integer"},
                "max_snippet_chars": {
                    "default": 160,
                    "title": "Max Snippet Chars",
                    "type": "integer",
                },
                "query": {"title": "Query", "type": "string"},
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "statuses": {
                    "anyOf": [
                        {"items": {"$ref": "#/$defs/Status"}, "type": "array"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "title": "Statuses",
                },
                "view": {
                    "default": "snippet",
                    "enum": ["snippet", "compact", "agent_index"],
                    "title": "View",
                    "type": "string",
                },
            },
            "required": ["query"],
            "title": "agent_practice_docs_searchArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_neighbors",
        "Graph neighbors (links + backlinks + convention edges) of a doc.\n\nReturns at most ``limit`` edges by default (0 = unlimited; negative is rejected).\n",
        {
            "$defs": {
                "EdgeKind": {
                    "enum": [
                        "refers_to",
                        "referred_by",
                        "supersedes",
                        "superseded_by",
                        "promotes_to",
                        "feeds",
                        "fed_by",
                        "blocks",
                        "blocked_by",
                        "evidence",
                    ],
                    "title": "EdgeKind",
                    "type": "string",
                }
            },
            "properties": {
                "depth": {"default": 1, "title": "Depth", "type": "integer"},
                "direction": {
                    "default": "both",
                    "enum": ["both", "in", "out"],
                    "title": "Direction",
                    "type": "string",
                },
                "edge_kinds": {
                    "anyOf": [
                        {"items": {"$ref": "#/$defs/EdgeKind"}, "type": "array"},
                        {"type": "null"},
                    ],
                    "default": None,
                    "title": "Edge Kinds",
                },
                "limit": {"default": 50, "title": "Limit", "type": "integer"},
                "path": {"title": "Path", "type": "string"},
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
            },
            "required": ["path"],
            "title": "agent_practice_docs_neighborsArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_show",
        'Fetch a doc\'s attributes and optionally a body view.\n\n``section`` requires ``heading``; ``range`` requires ``start_line``/\n``end_line`` (1-indexed, inclusive). ``max_chars`` caps section/range\nbodies (0 = unlimited; negative is rejected). ``include_body=True`` is\nequivalent to ``body_mode="full"`` (back-compat). Node-gating +\npath-escape safety run before any body work.\n',
        {
            "properties": {
                "body_mode": {
                    "default": "none",
                    "enum": [
                        "none",
                        "agent_index",
                        "headings",
                        "agent_index+headings",
                        "section",
                        "range",
                        "full",
                    ],
                    "title": "Body Mode",
                    "type": "string",
                },
                "end_line": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "End Line",
                },
                "heading": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Heading",
                },
                "include_body": {"default": False, "title": "Include Body", "type": "boolean"},
                "max_chars": {"default": 0, "title": "Max Chars", "type": "integer"},
                "path": {"title": "Path", "type": "string"},
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "start_line": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Start Line",
                },
            },
            "required": ["path"],
            "title": "agent_practice_docs_showArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_graph",
        "Return the doc graph; JSON format returns structured nodes/edges.\n\nBounds nodes and edges to ``limit`` by default (0 = unlimited; negative is rejected).\n",
        {
            "properties": {
                "format": {
                    "default": "json",
                    "enum": ["json", "dot", "mermaid"],
                    "title": "Format",
                    "type": "string",
                },
                "limit": {"default": 100, "title": "Limit", "type": "integer"},
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
            },
            "title": "agent_practice_docs_graphArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_status",
        "Health summary with backend, embedding health, and configured search intent.\n\n``semantic_search_configured``, ``semantic_search_backend``, ``semantic_mode``,\n``semantic_connect_only``, and ``semantic_device_policy`` are configuration.\n``semantic_error`` is runtime health, not configured intent or proof a search\ncompleted semantically. ``last_query_backend`` is the backend that actually\nserved the most recent search on this process's ``Tools`` instance for this\nrepo (``None`` before any search has run).\n",
        {
            "properties": {
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                }
            },
            "title": "agent_practice_docs_statusArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_doctor_md",
        "Read-only Markdown state diagnostics for Git-mode indexing.",
        {
            "properties": {
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                }
            },
            "title": "agent_practice_docs_doctor_mdArguments",
            "type": "object",
        },
    ),
]
