"""Expected MCP tools, second part: context init through the writing tools.

Follows ``inventory_mcp_read_tools`` in tool-listing order.
"""

from __future__ import annotations

from typing import Any

# name -> (description, input schema), in tool-listing order.
EXPECTED_MCP_MAINTENANCE_TOOLS: list[tuple[str, str, dict[str, Any]]] = [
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
