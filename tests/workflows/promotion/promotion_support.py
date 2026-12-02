"""Shared builders for the memory promotion workflow tests."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.memory.config import load_memory_config, select_memory_profile
from agent_practice_docs.memory.search.store import MemoryIndex, MemoryModelIdentity
from agent_practice_docs.workflows.promotion import MemoryPromotionService

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True)
class PromotionFixture:
    repo: Path
    config_path: Path
    source: Path
    profile: str
    repo_id: str
    entry_id: str


class StubEmbedding:
    def is_available(self, *, load: bool) -> bool:
        return True

    def model_identity(self) -> MemoryModelIdentity:
        return MemoryModelIdentity("promotion-test", "r1", 2)

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None:
        return [[0.0, 1.0] for _text in texts]

    def embed_query(self, text: str) -> list[float] | None:
        return [0.0, 1.0]


def write_templates(repo: Path) -> None:
    for folder, level in (
        ("research", "I1"),
        ("specs", "C1"),
    ):
        template = repo / "docs" / folder / "TEMPLATE.md"
        template.parent.mkdir(parents=True, exist_ok=True)
        template.write_text(
            "<!-- agent-practice-docs: ignore -->\n"
            "---\nStatus: {{STATUS}}\nOwner: <Owner>\nCreated: {{DATE}}\n"
            "Last verified: {{DATE}}\nKind: {{KIND}}\nLevel: "
            + level
            + "\n---\n\n# {{TITLE}}\n\n## Agent Index\n\n"
            "- **Kind:** {{KIND}}\n- **Status:** {{STATUS}}\n"
            "- **Level:** " + level + "\n- **Last verified:** {{DATE}}\n"
            "- **Read when:** <when a future agent should pull this up>\n"
            "- **Search terms:** <comma-separated keywords, error strings, component names>\n\n"
            "## Goal\n\nPlaceholder.\n\n## Method\n\nPlaceholder.\n\n"
            "## Evidence\n\nPlaceholder.\n\n## Conclusions\n\nPlaceholder.\n\n"
            "## Next steps\n\nPlaceholder.\n\n## What this does NOT establish\n\nPlaceholder.\n\n"
            "## Adversarial Review\n\nPlaceholder.\n",
            encoding="utf-8",
        )


def promotion_service(fixture: PromotionFixture) -> MemoryPromotionService:
    config = load_memory_config(fixture.config_path)
    index = MemoryIndex(config, select_memory_profile(config, fixture.profile))
    return MemoryPromotionService(repo=fixture.repo, index=index, current_repo_id=fixture.repo_id)


def request_json(
    fixture: PromotionFixture,
    *,
    kind: str = "research",
    status: str = "draft",
    slug: str = "private-note",
) -> str:
    request: dict[str, object] = {
        "entry_id": fixture.entry_id,
        "scope": "repo",
        "repo_id": fixture.repo_id,
        "kind": kind,
        "status": status,
        "slug": slug,
        "anchor_path": "docs/context/intent-map.md",
        "claims": [
            {
                "claim_id": "private-note-claim",
                "text": "The repository evidence supports this reviewed claim.",
                "evidence_paths": ["docs/evidence.md"],
            }
        ],
    }
    return json.dumps(request)
