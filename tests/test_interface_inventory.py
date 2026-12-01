"""Pins the complete CLI command paths and MCP tool, resource and prompt surface.

The command and tool data below was generated from the pre-split ``cli.py`` and ``server.py``;
the resources and prompts were captured from the server after the split. A command, tool,
resource or prompt that disappears, is renamed, or changes parameters or schema fails here.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import typer.main
from typer.core import TyperCommand, TyperGroup

from agent_practice_docs.interfaces.cli import app
from agent_practice_docs.interfaces.mcp import build_server

if TYPE_CHECKING:
    from pathlib import Path

# (command path, parameter names in declaration order), in help-listing order.
EXPECTED_CLI_COMMANDS: list[tuple[str, list[str]]] = [
    ("mcp", ["repo"]),
    (
        "search",
        [
            "query",
            "repo",
            "limit",
            "kind",
            "level",
            "status",
            "audience",
            "view",
            "max_snippet_chars",
            "json_output",
        ],
    ),
    ("neighbors", ["path", "repo", "depth"]),
    (
        "show",
        [
            "path",
            "repo",
            "body_mode",
            "section",
            "range_spec",
            "max_chars",
            "include_body",
            "json_output",
        ],
    ),
    ("graph", ["repo", "format"]),
    ("status", ["repo"]),
    ("warm", []),
    ("new", ["kind", "slug", "repo", "dry_run", "link", "status"]),
    ("context-init", ["repo"]),
    ("reindex", ["repo", "health"]),
    ("index-health", ["repo", "json_output", "types", "include_clean"]),
    ("cleanup", ["repo", "json_output", "types", "only", "dry_run", "apply", "plan_id", "yes"]),
    (
        "check",
        [
            "repo",
            "strict",
            "advisory",
            "json_output",
            "summary",
            "types",
            "output",
            "limit",
            "baseline",
            "update_baseline",
            "blocking_only",
        ],
    ),
    ("migrate-docs plan", ["repo", "ledger", "json_output", "types"]),
    ("embed-daemon status", []),
    ("embed-daemon loader-status", []),
    ("embed-daemon start", []),
    ("embed-daemon stop", ["socket_path"]),
    ("embed-daemon kill", ["force", "socket_path"]),
    ("embed-daemon up", ["wait", "no_spawn"]),
    ("embed-daemon warm", ["wait"]),
    ("config show", ["json_output"]),
    (
        "doc-retirer plan",
        ["repo", "json_output", "types", "only", "candidates_file", "include_stale"],
    ),
    (
        "doc-retirer apply",
        [
            "repo",
            "json_output",
            "plan_id",
            "yes",
            "types",
            "only",
            "candidates_file",
            "include_stale",
        ],
    ),
    ("handoff name", ["slug"]),
    ("handoff active", ["dir", "json", "scope", "worktree"]),
    ("handoff list", ["dir", "json", "scope", "worktree"]),
    ("handoff check-pointers", ["file", "root"]),
    ("handoff scan", ["file"]),
    ("handoff retire", ["predecessor", "successor", "archive_dir"]),
    ("handoff prune", ["archive_dir", "keep"]),
    ("doctor md", ["repo", "json_output"]),
    ("writing standard", ["scope", "format"]),
    (
        "writing check",
        [
            "file",
            "repo",
            "format",
            "profile",
            "definition_source",
            "link_source",
            "git_repo",
            "commit_url_template",
            "compare_url_template",
        ],
    ),
    (
        "writing prepare",
        [
            "file",
            "session",
            "repo",
            "json_output",
            "editable_lines",
            "protect_lines",
            "profile",
            "definition_source",
            "link_source",
            "git_repo",
            "commit_url_template",
            "compare_url_template",
        ],
    ),
    ("writing verify-edit", ["session", "session_sha256", "apply", "json_output"]),
    (
        "writing link-commits",
        ["file", "git_repo", "commit_url_template", "compare_url_template", "repo", "link_source"],
    ),
    ("writing frozen-regions", ["file", "repo", "json_output", "link_source"]),
    ("writing verify", ["base", "repo", "json_output"]),
    ("memory status", ["repo", "profile", "config"]),
    ("memory reindex", ["repo", "profile", "config"]),
    ("memory search", ["query", "repo", "profile", "config", "scope", "repo_id", "limit"]),
    ("memory show", ["entry_id", "repo", "profile", "config", "scope", "repo_id"]),
    ("memory wakeup", ["repo", "profile", "config", "scope", "repo_id", "limit", "max_characters"]),
    ("memory promote plan", ["request_json", "repo", "profile", "config"]),
    ("memory promote apply", ["plan_json", "confirmation_digest", "repo", "profile", "config"]),
]

# name -> (description, input schema), in tool-listing order.
EXPECTED_MCP_TOOLS: list[tuple[str, str, dict[str, Any]]] = [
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
        "Graph neighbors (links + backlinks + convention edges) of a doc.",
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
        "Return the doc graph; JSON format returns structured nodes/edges.",
        {
            "properties": {
                "format": {
                    "default": "json",
                    "enum": ["json", "dot", "mermaid"],
                    "title": "Format",
                    "type": "string",
                },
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
    (
        "agent_practice_docs_context_init",
        "Dry-run or create agent-practice-docs bootstrap files.",
        {
            "properties": {
                "apply": {"default": False, "title": "Apply", "type": "boolean"},
                "confirm": {"default": False, "title": "Confirm", "type": "boolean"},
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
            },
            "title": "agent_practice_docs_context_initArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_reindex",
        "Rebuild the index from disk; lexical unless semantic=True.",
        {
            "properties": {
                "health": {"default": False, "title": "Health", "type": "boolean"},
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "semantic": {"default": False, "title": "Semantic", "type": "boolean"},
            },
            "title": "agent_practice_docs_reindexArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_check",
        "Lifecycle/link issues with optional .agent-practice-docs baseline handling.",
        {
            "properties": {
                "advisory": {"default": False, "title": "Advisory", "type": "boolean"},
                "apply": {"default": False, "title": "Apply", "type": "boolean"},
                "baseline": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Baseline",
                },
                "confirm": {"default": False, "title": "Confirm", "type": "boolean"},
                "limit": {
                    "anyOf": [{"type": "integer"}, {"type": "null"}],
                    "default": None,
                    "title": "Limit",
                },
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "strict": {"default": False, "title": "Strict", "type": "boolean"},
                "summary": {"default": False, "title": "Summary", "type": "boolean"},
                "types": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "title": "Types",
                },
            },
            "title": "agent_practice_docs_checkArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_migrate_plan",
        "Build a structured migration plan from a lifecycle ledger.",
        {
            "properties": {
                "ledger": {"title": "Ledger", "type": "string"},
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "types": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "title": "Types",
                },
            },
            "required": ["ledger"],
            "title": "agent_practice_docs_migrate_planArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_index_health",
        "Compare DB baseline to current discovery without rebuilding first.",
        {
            "properties": {
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                }
            },
            "title": "agent_practice_docs_index_healthArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_cleanup",
        "Dry-run cleanup plan or apply a confirmed current plan.",
        {
            "properties": {
                "apply": {"default": False, "title": "Apply", "type": "boolean"},
                "confirm": {"default": False, "title": "Confirm", "type": "boolean"},
                "only": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "title": "Only",
                },
                "plan_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Plan Id",
                },
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "types": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "title": "Types",
                },
            },
            "title": "agent_practice_docs_cleanupArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_doc_retirer_plan",
        "Build a read-only document retirement plan.",
        {
            "properties": {
                "candidates": {
                    "anyOf": [
                        {
                            "items": {"additionalProperties": True, "type": "object"},
                            "type": "array",
                        },
                        {"type": "null"},
                    ],
                    "default": None,
                    "title": "Candidates",
                },
                "include_stale": {"default": False, "title": "Include Stale", "type": "boolean"},
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
            },
            "title": "agent_practice_docs_doc_retirer_planArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_doc_retirer_apply",
        "Apply a recomputed current document retirement plan after confirmation.",
        {
            "properties": {
                "apply": {"default": False, "title": "Apply", "type": "boolean"},
                "candidates": {
                    "anyOf": [
                        {
                            "items": {"additionalProperties": True, "type": "object"},
                            "type": "array",
                        },
                        {"type": "null"},
                    ],
                    "default": None,
                    "title": "Candidates",
                },
                "confirm": {"default": False, "title": "Confirm", "type": "boolean"},
                "include_stale": {"default": False, "title": "Include Stale", "type": "boolean"},
                "plan_id": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Plan Id",
                },
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
            },
            "title": "agent_practice_docs_doc_retirer_applyArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_semantic_daemon_status",
        "Report semantic daemon process/socket state without spawning it.",
        {
            "properties": {},
            "title": "agent_practice_docs_semantic_daemon_statusArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_semantic_daemon_ensure",
        "Bring the semantic daemon to a ready model, waiting gracefully.\n\nBlocks up to timeout_sec while the daemon loads and returns the final\nstatus object (state, resident, device, device_policy, degraded_reason,\nerror). Not on the lexical read path. Readiness does not predict that an\nembedding will finish, so a ``ready`` daemon is also probed once with a\nshort, non-retrying embed request; the outcome is reported under\n``probe`` (``None`` when the daemon did not reach ``ready``). A failed\nprobe never changes ``state``.\n",
        {
            "properties": {
                "timeout_sec": {"default": 300.0, "title": "Timeout Sec", "type": "number"}
            },
            "title": "agent_practice_docs_semantic_daemon_ensureArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_semantic_daemon_stop",
        "Ask the running semantic daemon to shut down gracefully.",
        {
            "properties": {},
            "title": "agent_practice_docs_semantic_daemon_stopArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_semantic_daemon_kill",
        "Signal the recorded semantic daemon after validating private metadata.",
        {
            "properties": {"force": {"default": False, "title": "Force", "type": "boolean"}},
            "title": "agent_practice_docs_semantic_daemon_killArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_handoff_name",
        "Compute the timestamped handoff filename for a slug.",
        {
            "properties": {
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "slug": {"title": "Slug", "type": "string"},
            },
            "required": ["slug"],
            "title": "agent_practice_docs_handoff_nameArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_handoff_active",
        "Select the active handoff; returns selected/others/malformed as fields.",
        {
            "properties": {
                "handoff_dir": {
                    "default": "docs/handoff",
                    "title": "Handoff Dir",
                    "type": "string",
                },
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "scope": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Scope",
                },
                "worktree": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Worktree",
                },
            },
            "title": "agent_practice_docs_handoff_activeArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_handoff_list",
        "List active handoffs with scope/worktree/branch metadata.",
        {
            "properties": {
                "handoff_dir": {
                    "default": "docs/handoff",
                    "title": "Handoff Dir",
                    "type": "string",
                },
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "scope": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Scope",
                },
                "worktree": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Worktree",
                },
            },
            "title": "agent_practice_docs_handoff_listArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_handoff_check_pointers",
        "Report ## Pointers targets that no longer exist under root.",
        {
            "properties": {
                "file": {"title": "File", "type": "string"},
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "root": {"default": ".", "title": "Root", "type": "string"},
            },
            "required": ["file"],
            "title": "agent_practice_docs_handoff_check_pointersArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_handoff_scan",
        "Scan a handoff for secret-looking spans; snippets are masked.\n\nAt most one hit is reported per line (the first / most specific match).\n",
        {
            "properties": {
                "file": {"title": "File", "type": "string"},
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
            },
            "required": ["file"],
            "title": "agent_practice_docs_handoff_scanArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_handoff_retire",
        "Archive the predecessor handoff under archive_dir; requires confirm=True.",
        {
            "properties": {
                "archive_dir": {
                    "default": "docs/_archive/handoff",
                    "title": "Archive Dir",
                    "type": "string",
                },
                "confirm": {"default": False, "title": "Confirm", "type": "boolean"},
                "predecessor": {"title": "Predecessor", "type": "string"},
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "successor": {"title": "Successor", "type": "string"},
            },
            "required": ["predecessor", "successor"],
            "title": "agent_practice_docs_handoff_retireArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_handoff_prune",
        "Delete all but the newest `keep` archived handoffs; requires confirm=True.",
        {
            "properties": {
                "archive_dir": {
                    "default": "docs/_archive/handoff",
                    "title": "Archive Dir",
                    "type": "string",
                },
                "confirm": {"default": False, "title": "Confirm", "type": "boolean"},
                "keep": {"default": 20, "title": "Keep", "type": "integer"},
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
            },
            "title": "agent_practice_docs_handoff_pruneArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_list_issues",
        "List agent-practice-docs issues, optionally filtered by issue type.",
        {
            "properties": {
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "types": {
                    "anyOf": [{"items": {"type": "string"}, "type": "array"}, {"type": "null"}],
                    "default": None,
                    "title": "Types",
                },
            },
            "title": "agent_practice_docs_list_issuesArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_writing_standard",
        'Return the vendored writing standard for ``scope``.\n\n``scope="communication"`` (default) is hermetic (C2/R2): it returns\nvendored package data (``standard_version`` + body) and never calls\n``resolve_repo``/``load_config`` — safe with no repo, index, or git.\n\n``scope="doc"`` appends the doc-editing addendum and, when a repo\nresolves, an active-region-kinds summary from that repo\'s config. When\nresolution fails (off-repo), it degrades gracefully: it returns the\ncommunication body + addendum plus a ``note`` that the freeze contract\nneeds a repo, rather than raising ``RepoResolutionError``.\n',
        {
            "properties": {
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
                "scope": {
                    "default": "communication",
                    "enum": ["communication", "doc"],
                    "title": "Scope",
                    "type": "string",
                },
            },
            "title": "agent_practice_docs_writing_standardArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_writing_frozen_regions",
        "Report the machine-owned frozen regions for a doc under a repo.\n\nResolves a repo + config. With ``file`` (repo-relative), reads the text\nand returns the frozen regions, including ``linked_heading`` regions for\nheadings that links in the working tree name by fragment; each region's\n``linked_from`` lists the linking files. Without ``file``, returns the\nactive region-kind shape under this repo's config.\n",
        {
            "properties": {
                "file": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "File",
                },
                "repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Repo",
                },
            },
            "title": "agent_practice_docs_writing_frozen_regionsArguments",
            "type": "object",
        },
    ),
    (
        "agent_practice_docs_writing_check",
        "Check a doc for readability flags, resolved references and protected headings.\n\nReturns the same ``agent_practice_docs.writing.check/1`` object as\n``agent-practice-docs writing check --format json``. ``file`` and ``profile`` are\nrepo-relative; ``git_repo`` is the path of a Git repository whose commits\nthe doc names. The flags are advice and never block. The tool reads the\nworking tree on each call, so linked headings are current.\n",
        {
            "properties": {
                "file": {"title": "File", "type": "string"},
                "git_repo": {
                    "anyOf": [{"type": "string"}, {"type": "null"}],
                    "default": None,
                    "title": "Git Repo",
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
            "required": ["file"],
            "title": "agent_practice_docs_writing_checkArguments",
            "type": "object",
        },
    ),
]


def _walk(command: object, path: tuple[str, ...], found: list[tuple[str, list[str]]]) -> None:
    if isinstance(command, TyperGroup):
        for name, sub in command.commands.items():
            _walk(sub, (*path, name), found)
        return
    if not isinstance(command, TyperCommand):
        msg = f"unexpected command type at {' '.join(path)!r}: {type(command).__name__}"
        raise TypeError(msg)
    found.append((" ".join(path), [param.name or "" for param in command.params]))


def test_cli_command_paths_and_parameters_are_unchanged() -> None:
    found: list[tuple[str, list[str]]] = []
    _walk(typer.main.get_command(app), (), found)
    assert found == EXPECTED_CLI_COMMANDS


def test_mcp_tool_names_descriptions_and_schemas_are_unchanged(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    tools = asyncio.run(build_server(tmp_path).list_tools())
    found = [(tool.name, tool.description or "", tool.inputSchema) for tool in tools]
    assert found == EXPECTED_MCP_TOOLS


# (uri, name, description, mime type), in registration order. Captured from the server after
# the interface split; the pre-split server registered the same three writing resources.
EXPECTED_MCP_RESOURCES: list[tuple[str, str, str | None, str | None]] = [
    (
        "agent-practice-docs://writing/communication-standard",
        "writing_communication_standard_resource",
        "Communication standard body (static package data; no repo).",
        "text/plain",
    ),
    (
        "agent-practice-docs://writing/avoided-words",
        "writing_avoided_words_resource",
        "Avoided-words blocklist body (static package data; no repo).",
        "text/plain",
    ),
    (
        "agent-practice-docs://writing/frozen-regions",
        "writing_frozen_regions_resource",
        "Active frozen-region kinds for the server's repo.\n\n"
        "May resolve the server's ``repo``; if resolution fails off-repo it returns\n"
        "a degraded contract (defaults, with a ``note``) rather than crashing.\n",
        "text/plain",
    ),
]

# (name, description, argument names), in registration order.
EXPECTED_MCP_PROMPTS: list[tuple[str, str | None, list[str]]] = [
    (
        "communication-standard",
        "One-shot communication standard body for a system frame (static data).",
        [],
    ),
]


def test_mcp_resources_are_unchanged(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    server = build_server(tmp_path)
    resources = asyncio.run(server.list_resources())
    found = [(str(item.uri), item.name, item.description, item.mimeType) for item in resources]
    assert found == EXPECTED_MCP_RESOURCES
    assert asyncio.run(server.list_resource_templates()) == []


def test_mcp_prompts_are_unchanged(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    prompts = asyncio.run(build_server(tmp_path).list_prompts())
    found = [
        (item.name, item.description, [argument.name for argument in item.arguments or []])
        for item in prompts
    ]
    assert found == EXPECTED_MCP_PROMPTS
