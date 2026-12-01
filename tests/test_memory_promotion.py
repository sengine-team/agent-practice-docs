"""Durable, evidence-bound promotion tests over a real private memory index."""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import os
import shutil
import stat
import time
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from mcp.types import TextContent
from typer.testing import CliRunner

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.discover import discover_docs
from agent_practice_docs.core.type_defs import JsonObject, JsonValue, is_json_object, is_json_value
from agent_practice_docs.interfaces.cli import app
from agent_practice_docs.interfaces.mcp import build_server
from agent_practice_docs.memory.config import load_memory_config, select_memory_profile
from agent_practice_docs.memory.identity import memory_entry_id, resolve_memory_repo_identity
from agent_practice_docs.memory.search.store import MemoryIndex, MemoryModelIdentity
from agent_practice_docs.memory.state import MemoryStateBusyError, open_memory_connection
from agent_practice_docs.workflows.promotion import (
    MemoryPromotionError,
    MemoryPromotionRecoveryRequiredError,
    MemoryPromotionService,
    PromotionReceipt,
    promotion_plan_from_json,
    promotion_plan_to_json,
    promotion_request_from_json,
    render_promotion_output,
)
from tests.conftest import make_git_repo

if TYPE_CHECKING:
    from collections.abc import Generator


@dataclass(frozen=True)
class PromotionFixture:
    repo: Path
    config_path: Path
    source: Path
    profile: str
    repo_id: str
    entry_id: str


class _Embedding:
    def is_available(self, *, load: bool) -> bool:
        return True

    def model_identity(self) -> MemoryModelIdentity:
        return MemoryModelIdentity("promotion-test", "r1", 2)

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None:
        return [[0.0, 1.0] for _text in texts]

    def embed_query(self, text: str) -> list[float] | None:
        return [0.0, 1.0]


_RUNNER = CliRunner()


@pytest.fixture()
def promotion_fixture(tmp_path: Path) -> Generator[PromotionFixture]:
    """Create canonical templates, a prepared anchor, and one declared memory source."""
    repo = tmp_path / "repo"
    repo.mkdir()
    make_git_repo(repo, {".gitkeep": "fixture\n"})
    today = date.today().isoformat()
    destination = f"{today}-private-note.md"
    _write_templates(repo)
    anchor = repo / "docs" / "context" / "intent-map.md"
    anchor.parent.mkdir(parents=True)
    anchor.write_text(
        "# Intent map\n\n[planned research](../research/" + destination + ")\n",
        encoding="utf-8",
    )
    evidence = repo / "docs" / "evidence.md"
    evidence.write_text("# Evidence\n\nverified repository evidence\n", encoding="utf-8")
    (repo / "agent-practice-docs.toml").write_text(
        'schema_version = 1\nroots = ["docs"]\nmode = "filesystem"\nconvention = "agent-index"\n',
        encoding="utf-8",
    )
    repo_id = resolve_memory_repo_identity(repo).repo_id
    source = tmp_path / "source"
    source.mkdir()
    (source / "note.md").write_text("# Private note\n\nprivate promoted fact\n", encoding="utf-8")
    private_root = Path.home() / f".agent-practice-docs-memory-promotion-{uuid4().hex}"
    private_root.mkdir(mode=0o700)
    config_path = private_root / "memory.toml"
    config_path.write_text(
        "\n".join(
            (
                "schema_version = 1",
                f"state_root = {json.dumps(str(private_root / 'state'))}",
                "",
                "[profiles.owner]",
                "sources = [",
                "  {"
                ' id = "repo-source", source_kind = "markdown", scope = "repo", '
                f"root = {json.dumps(str(source))}, repo_id = {json.dumps(repo_id)} "
                "}",
                "]",
                "",
            )
        ),
        encoding="utf-8",
    )
    config_path.chmod(0o600)
    config = load_memory_config(config_path)
    index = MemoryIndex(config, select_memory_profile(config, "owner"))
    result = index.reindex(_Embedding())
    assert result.indexed_entries == 1
    try:
        yield PromotionFixture(
            repo,
            config_path,
            source,
            "owner",
            repo_id,
            memory_entry_id("owner", "repo-source", "note.md"),
        )
    finally:
        shutil.rmtree(private_root)


def _write_templates(repo: Path) -> None:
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


def _service(fixture: PromotionFixture) -> MemoryPromotionService:
    config = load_memory_config(fixture.config_path)
    index = MemoryIndex(config, select_memory_profile(config, fixture.profile))
    return MemoryPromotionService(repo=fixture.repo, index=index, current_repo_id=fixture.repo_id)


def _request_json(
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


_CANONICAL_RELATES_PLACEHOLDER = "- **Relates to:** [<governed doc>](<relative/path.md>)"
_PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("kind", "folder"),
    (("research", "research"), ("spec", "specs")),
)
def test_promotion_applies_real_templates_with_a_relative_anchor_link(
    promotion_fixture: PromotionFixture, kind: str, folder: str
) -> None:
    template = promotion_fixture.repo / "docs" / folder / "TEMPLATE.md"
    template.write_bytes((_PROJECT_ROOT / "docs" / folder / "TEMPLATE.md").read_bytes())
    destination_name = f"{date.today().isoformat()}-private-note.md"
    anchor = promotion_fixture.repo / "docs" / "context" / "intent-map.md"
    anchor.write_text(
        f"# Intent map\n\n[planned promotion](../{folder}/{destination_name})\n",
        encoding="utf-8",
    )
    source_bytes = (promotion_fixture.source / "note.md").read_bytes()
    anchor_bytes = anchor.read_bytes()
    template_bytes = template.read_bytes()

    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture, kind=kind)))
    receipt = service.apply(plan, confirmation_digest=plan.plan_digest)

    assert receipt.check_result == "lexical-strict-ok"
    assert "- **Relates to:** [docs/context/intent-map.md](../context/intent-map.md)" in plan.output
    assert _CANONICAL_RELATES_PLACEHOLDER not in plan.output
    assert (promotion_fixture.repo / plan.destination).read_text(encoding="utf-8") == plan.output
    assert (promotion_fixture.source / "note.md").read_bytes() == source_bytes
    assert anchor.read_bytes() == anchor_bytes
    assert template.read_bytes() == template_bytes


def test_promotion_preserves_a_concrete_template_link(
    promotion_fixture: PromotionFixture,
) -> None:
    template = promotion_fixture.repo / "docs" / "research" / "TEMPLATE.md"
    concrete_link = "- **Relates to:** [Approved anchor](../context/intent-map.md)"
    template.write_text(
        (_PROJECT_ROOT / "docs" / "research" / "TEMPLATE.md")
        .read_text(encoding="utf-8")
        .replace(_CANONICAL_RELATES_PLACEHOLDER, concrete_link),
        encoding="utf-8",
    )

    plan = _service(promotion_fixture).plan(
        promotion_request_from_json(_request_json(promotion_fixture))
    )

    assert concrete_link in plan.output


def test_plan_apply_is_new_only_revalidated_and_idempotent(
    promotion_fixture: PromotionFixture,
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))
    assert plan.destination.startswith(f"docs/research/{date.today().isoformat()}-")
    assert "\n## Promotion evidence\n\n- `docs/evidence.md`\n\n" in plan.output
    assert "Claims marked unverified" not in plan.output
    decoded = promotion_plan_from_json(promotion_plan_to_json(plan))
    assert decoded == plan
    receipt = service.apply(plan, confirmation_digest=plan.plan_digest)
    assert receipt.destination == plan.destination
    assert (promotion_fixture.repo / plan.destination).read_text(encoding="utf-8") == plan.output
    assert service.apply(plan, confirmation_digest=plan.plan_digest) == receipt
    with pytest.raises(MemoryPromotionError, match="already exists"):
        service.plan(promotion_request_from_json(_request_json(promotion_fixture)))


@pytest.mark.parametrize(
    ("kind", "folder"),
    (("research", "research"), ("spec", "specs")),
)
def test_draft_memory_only_promotion_is_explicitly_unverified_and_applies(
    promotion_fixture: PromotionFixture, kind: str, folder: str
) -> None:
    slug = f"memory-only-{kind}"
    destination = f"{date.today().isoformat()}-{slug}.md"
    anchor = promotion_fixture.repo / "docs" / "context" / "intent-map.md"
    anchor.write_text(
        f"# Intent map\n\n[planned promotion](../{folder}/{destination})\n", encoding="utf-8"
    )
    request_value: object = json.loads(_request_json(promotion_fixture, kind=kind, slug=slug))
    assert isinstance(request_value, dict)
    request_value["claims"] = [
        {
            "claim_id": "memory-only-claim",
            "text": "This claim came from scoped private memory.",
            "evidence_paths": [],
        }
    ]
    source = promotion_fixture.source / "note.md"
    source_before = source.read_bytes()

    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(json.dumps(request_value)))
    receipt = service.apply(plan, confirmation_digest=plan.plan_digest)

    assert plan.evidence == ()
    assert "No repository evidence was supplied" in plan.output
    assert "every promotion claim remains unverified" in plan.output
    assert receipt.plan_digest == plan.plan_digest
    assert (promotion_fixture.repo / plan.destination).read_text(encoding="utf-8") == plan.output
    assert source.read_bytes() == source_before


def test_active_memory_only_promotion_is_rejected_before_approval_validation(
    promotion_fixture: PromotionFixture,
) -> None:
    request_value: object = json.loads(_request_json(promotion_fixture, status="active"))
    assert isinstance(request_value, dict)
    request_value["claims"] = [
        {
            "claim_id": "memory-only-claim",
            "text": "This claim came from scoped private memory.",
            "evidence_paths": [],
        }
    ]

    with pytest.raises(MemoryPromotionError, match="active promotion claim requires evidence"):
        _service(promotion_fixture).plan(promotion_request_from_json(json.dumps(request_value)))


def test_draft_mixed_evidence_marks_each_memory_only_claim_unverified_and_applies(
    promotion_fixture: PromotionFixture,
) -> None:
    slug = "mixed-evidence-draft"
    destination = f"{date.today().isoformat()}-{slug}.md"
    anchor = promotion_fixture.repo / "docs" / "context" / "intent-map.md"
    anchor.write_text(
        f"# Intent map\n\n[planned promotion](../research/{destination})\n", encoding="utf-8"
    )
    request_value: object = json.loads(_request_json(promotion_fixture, slug=slug))
    assert isinstance(request_value, dict)
    request_value["claims"] = [
        {
            "claim_id": "evidence-backed-claim",
            "text": "This claim has repository evidence.",
            "evidence_paths": ["docs/evidence.md"],
        },
        {
            "claim_id": "memory-only-claim",
            "text": "This claim came only from scoped private memory.",
            "evidence_paths": [],
        },
    ]

    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(json.dumps(request_value)))
    receipt = service.apply(plan, confirmation_digest=plan.plan_digest)

    assert tuple(item.path for item in plan.evidence) == ("docs/evidence.md",)
    assert "- **evidence-backed-claim:** This claim has repository evidence." in plan.output
    assert (
        "- **memory-only-claim:** This claim came only from scoped private memory. _(unverified: no repository evidence was supplied)_"
        in plan.output
    )
    assert (
        "- **memory-only-claim:** No repository evidence was supplied; this claim remains unverified."
        in plan.output
    )
    assert receipt.plan_digest == plan.plan_digest


def test_terminal_promotion_journals_do_not_replay_during_a_second_promotion(
    promotion_fixture: PromotionFixture,
) -> None:
    service = _service(promotion_fixture)
    first_plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))
    first_receipt = service.apply(first_plan, confirmation_digest=first_plan.plan_digest)
    first_document = promotion_fixture.repo / first_plan.destination
    first_document.write_text(
        first_document.read_text(encoding="utf-8") + "\nCanonical editorial revision.\n",
        encoding="utf-8",
    )
    second_slug = "second-private-note"
    second_destination = f"{date.today().isoformat()}-{second_slug}.md"
    anchor = promotion_fixture.repo / "docs" / "context" / "intent-map.md"
    anchor.write_text(
        anchor.read_text(encoding="utf-8")
        + f"\n[second planned research](../research/{second_destination})\n",
        encoding="utf-8",
    )
    second_plan = service.plan(
        promotion_request_from_json(_request_json(promotion_fixture, slug=second_slug))
    )
    second_receipt = service.apply(second_plan, confirmation_digest=second_plan.plan_digest)
    assert second_receipt.plan_digest == second_plan.plan_digest
    assert (promotion_fixture.repo / second_plan.destination).exists()
    with pytest.raises(MemoryPromotionRecoveryRequiredError, match="hash differs"):
        service.apply(first_plan, confirmation_digest=first_receipt.plan_digest)


def test_active_plan_requires_current_structured_approval(
    promotion_fixture: PromotionFixture,
) -> None:
    request = json.loads(_request_json(promotion_fixture, status="active"))
    assert isinstance(request, dict)
    request["approval_path"] = "docs/approval.md"
    approval = promotion_fixture.repo / "docs" / "approval.md"
    approval.write_text(
        "---\nStatus: active\npromotion_approval:\n  proposed_output_sha256: wrong\n"
        "  approver: reviewer\n  expires_at: 2030-01-01\n"
        "  claims: []\n---\n\n# Approval\n\n## Agent Index\n\n"
        "- **Status:** active\n",
        encoding="utf-8",
    )
    with pytest.raises(MemoryPromotionError, match="output hash"):
        _service(promotion_fixture).plan(promotion_request_from_json(json.dumps(request)))


def test_active_plan_requires_exact_claim_evidence_approval_bindings(
    promotion_fixture: PromotionFixture,
) -> None:
    request_value = json.loads(_request_json(promotion_fixture, status="active"))
    assert isinstance(request_value, dict)
    request_value["approval_path"] = "docs/approval.md"
    request = promotion_request_from_json(json.dumps(request_value))
    service = _service(promotion_fixture)
    _destination, output = render_promotion_output(
        promotion_fixture.repo, request, "# Private note\n\nprivate promoted fact\n"
    )
    output_hash = hashlib.sha256(output.encode("utf-8")).hexdigest()
    evidence_hash = hashlib.sha256(
        (promotion_fixture.repo / "docs/evidence.md").read_bytes()
    ).hexdigest()
    approval = promotion_fixture.repo / "docs" / "approval.md"
    approval.write_text(
        "---\nStatus: active\npromotion_approval:\n"
        f"  proposed_output_sha256: {output_hash}\n"
        "  approver: reviewer\n  expires_at: 2030-01-01T00:00:00+00:00\n"
        "  claims:\n    - id: private-note-claim\n      evidence:\n"
        f"        - path: docs/evidence.md\n          sha256: {evidence_hash}\n"
        "          method: repository inspection\n          result: verified\n"
        "---\n\n# Approval\n\n## Agent Index\n\n- **Status:** active\n",
        encoding="utf-8",
    )
    plan = service.plan(request)
    assert plan.status == "active"
    assert plan.approval_hash is not None
    approval.write_text(
        approval.read_text(encoding="utf-8").replace(
            "result: verified", "result: verified\n          extra: no"
        ),
        encoding="utf-8",
    )
    with pytest.raises(MemoryPromotionError, match="evidence"):
        service.plan(request)
    approval.write_text(
        approval.read_text(encoding="utf-8")
        .replace("          extra: no\n", "")
        .replace("2030-01-01", "2000-01-01"),
        encoding="utf-8",
    )
    with pytest.raises(MemoryPromotionError, match="expired"):
        service.plan(request)
    with pytest.raises(MemoryPromotionError, match="expired"):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    approval.write_text(
        approval.read_text(encoding="utf-8").replace("2000-01-01", "2030-01-01T00:00:00"),
        encoding="utf-8",
    )
    with pytest.raises(MemoryPromotionError, match="unknown expiry"):
        service.plan(request)


def test_active_approval_rejects_duplicate_yaml_binding_keys(
    promotion_fixture: PromotionFixture,
) -> None:
    request_value = json.loads(_request_json(promotion_fixture, status="active"))
    assert isinstance(request_value, dict)
    request_value["approval_path"] = "docs/approval.md"
    approval = promotion_fixture.repo / "docs" / "approval.md"
    approval.write_text(
        "---\nStatus: active\npromotion_approval:\n"
        "  proposed_output_sha256: first\n  proposed_output_sha256: second\n"
        "  approver: reviewer\n  expires_at: 2030-01-01\n  claims: []\n"
        "---\n\n# Approval\n\n## Agent Index\n\n- **Status:** active\n",
        encoding="utf-8",
    )
    with pytest.raises(MemoryPromotionError, match="duplicate mapping keys"):
        _service(promotion_fixture).plan(promotion_request_from_json(json.dumps(request_value)))


def test_apply_rejects_source_changes_that_the_memory_index_has_not_seen(
    promotion_fixture: PromotionFixture,
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))
    source = promotion_fixture.source / "note.md"
    source.write_text("# Private note\n\nchanged after planning\n", encoding="utf-8")
    with pytest.raises(MemoryPromotionError, match="changed since indexing"):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    assert not (promotion_fixture.repo / plan.destination).exists()


def test_apply_rejects_final_destination_and_parent_symlink_substitution(
    promotion_fixture: PromotionFixture,
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))
    destination = promotion_fixture.repo / plan.destination
    destination.symlink_to(promotion_fixture.repo / "docs/evidence.md")
    with pytest.raises(MemoryPromotionError, match="final component is a symlink"):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    destination.unlink()
    research = promotion_fixture.repo / "docs/research"
    replacement = promotion_fixture.repo / "docs/research-real"
    research.rename(replacement)
    research.symlink_to(replacement, target_is_directory=True)
    with pytest.raises(MemoryPromotionError, match="symlink"):
        service.apply(plan, confirmation_digest=plan.plan_digest)


def test_apply_rejects_unsafe_existing_staging_directory_without_repairing_it(
    promotion_fixture: PromotionFixture,
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))
    staging = promotion_fixture.repo / "docs/research/.agent-practice-docs-memory-promotion-staging"
    staging.mkdir(mode=0o755)
    with pytest.raises(MemoryPromotionRecoveryRequiredError, match="not private"):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    assert stat.S_IMODE(staging.stat().st_mode) == 0o755
    assert not (staging / ".nobackup").exists()


def test_line_ending_changes_in_evidence_invalidate_the_byte_bound_plan(
    promotion_fixture: PromotionFixture,
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))
    evidence = promotion_fixture.repo / "docs/evidence.md"
    evidence.write_bytes(evidence.read_bytes().replace(b"\n", b"\r\n"))
    with pytest.raises(MemoryPromotionError, match="evidence changed"):
        service.apply(plan, confirmation_digest=plan.plan_digest)


@pytest.mark.parametrize("path", ["docs/context/intent-map.md", "docs/evidence.md"])
def test_apply_rejects_anchor_or_evidence_changes_after_planning(
    promotion_fixture: PromotionFixture, path: str
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))
    changed = promotion_fixture.repo / path
    changed.write_text(changed.read_text(encoding="utf-8") + "\nchanged\n", encoding="utf-8")
    with pytest.raises(MemoryPromotionError, match="changed since planning"):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    assert not (promotion_fixture.repo / plan.destination).exists()


def test_failed_post_publication_check_compensates_only_the_staged_document(
    promotion_fixture: PromotionFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))

    def fail_check(_service: MemoryPromotionService) -> str:
        raise MemoryPromotionError("injected lexical failure")

    monkeypatch.setattr(MemoryPromotionService, "_run_lexical_strict_check", fail_check)
    with pytest.raises(MemoryPromotionError, match="injected lexical failure"):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    assert not (promotion_fixture.repo / plan.destination).exists()
    journals = tuple((service.index.paths.directory / "promotion-journal").glob("*.json"))
    assert len(journals) == 1
    assert json.loads(journals[0].read_text(encoding="utf-8"))["phase"] == "rolled_back"


def test_real_dangling_governed_link_fails_strict_check_and_compensates(
    promotion_fixture: PromotionFixture,
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))
    (promotion_fixture.repo / "docs" / "broken.md").write_text(
        "# Broken\n\n[missing](missing.md)\n", encoding="utf-8"
    )
    with pytest.raises(MemoryPromotionError, match="lexical strict integrity check failed"):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    assert not (promotion_fixture.repo / plan.destination).exists()


def test_check_result_is_durable_before_receipt(
    promotion_fixture: PromotionFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))

    def refuse_receipt(
        instance: MemoryPromotionService, current_plan: object, check_result: object
    ) -> object:
        journals = tuple((instance.index.paths.directory / "promotion-journal").glob("*.json"))
        assert len(journals) == 1
        journal = json.loads(journals[0].read_text(encoding="utf-8"))
        assert journal["phase"] == "checked"
        assert journal["check_result"] == "lexical-strict-ok"
        raise MemoryPromotionError("simulated receipt failure")

    monkeypatch.setattr(MemoryPromotionService, "_insert_receipt", refuse_receipt)
    with pytest.raises(MemoryPromotionError, match="simulated receipt failure"):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    assert not (promotion_fixture.repo / plan.destination).exists()
    journals = tuple((service.index.paths.directory / "promotion-journal").glob("*.json"))
    assert len(journals) == 1
    assert json.loads(journals[0].read_text(encoding="utf-8"))["phase"] == "rolled_back"


def test_crash_after_checked_phase_recovers_before_a_later_apply(
    promotion_fixture: PromotionFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))

    def crash_after_check(
        _instance: MemoryPromotionService, _plan: object, _check_result: object
    ) -> object:
        raise KeyboardInterrupt("simulated process termination")

    monkeypatch.setattr(MemoryPromotionService, "_insert_receipt", crash_after_check)
    with pytest.raises(KeyboardInterrupt, match="simulated process termination"):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    published = promotion_fixture.repo / plan.destination
    assert published.exists()
    stage = next(
        (
            promotion_fixture.repo / "docs/research/.agent-practice-docs-memory-promotion-staging"
        ).glob("*.stage")
    )
    assert stage.suffix == ".stage"
    config = load_config(promotion_fixture.repo)
    discovered = {
        str(item)
        for item in discover_docs(
            promotion_fixture.repo,
            config.roots,
            config.mode,
            include=config.include,
            include_untracked=config.index_untracked,
            exclude=config.exclude,
        )
    }
    assert str(stage.relative_to(promotion_fixture.repo)) not in discovered
    recovered = _service(promotion_fixture)
    monkeypatch.undo()
    receipt = recovered.apply(plan, confirmation_digest=plan.plan_digest)
    assert receipt.plan_digest == plan.plan_digest
    assert published.read_text(encoding="utf-8") == plan.output


def test_receipt_commit_before_journal_transition_recovers_publication(
    promotion_fixture: PromotionFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))
    journal_directory = service.index.paths.directory / "promotion-journal"

    def commit_receipt_then_block_journal(
        instance: MemoryPromotionService, current_plan: object, check_result: object
    ) -> PromotionReceipt:
        assert isinstance(check_result, str)
        receipt = PromotionReceipt(
            "boundary-receipt",
            plan.plan_digest,
            plan.destination,
            plan.output_hash,
            plan.source_hash,
            plan.evidence,
            plan.approval_hash,
            check_result,
            time.time_ns(),
        )
        connection = open_memory_connection(instance.index.paths, writable=True)
        try:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS memory_promotion_receipts("
                "plan_digest TEXT PRIMARY KEY, receipt_json TEXT NOT NULL)"
            )
            connection.execute(
                "INSERT INTO memory_promotion_receipts(plan_digest, receipt_json) VALUES (?,?)",
                (plan.plan_digest, json.dumps(asdict(receipt), sort_keys=True)),
            )
        finally:
            connection.close()
        journal_directory.chmod(0o500)
        return receipt

    monkeypatch.setattr(
        MemoryPromotionService, "_insert_receipt", commit_receipt_then_block_journal
    )
    try:
        with pytest.raises(PermissionError):
            service.apply(plan, confirmation_digest=plan.plan_digest)
    finally:
        journal_directory.chmod(0o700)
    assert (promotion_fixture.repo / plan.destination).exists()
    monkeypatch.undo()
    receipt = _service(promotion_fixture).apply(plan, confirmation_digest=plan.plan_digest)
    assert receipt.receipt_id == "boundary-receipt"
    assert _service(promotion_fixture).apply(plan, confirmation_digest=plan.plan_digest) == receipt


def test_missing_journal_target_in_pending_locator_blocks_recovery(
    promotion_fixture: PromotionFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))

    def crash_after_check(
        _instance: MemoryPromotionService, _plan: object, _check_result: object
    ) -> object:
        raise KeyboardInterrupt("simulated process termination")

    monkeypatch.setattr(MemoryPromotionService, "_insert_receipt", crash_after_check)
    with pytest.raises(KeyboardInterrupt):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    journal = next((service.index.paths.directory / "promotion-journal").glob("*.json"))
    journal.unlink()
    monkeypatch.undo()
    with pytest.raises(MemoryPromotionRecoveryRequiredError, match="recovery path component"):
        _service(promotion_fixture).apply(plan, confirmation_digest=plan.plan_digest)


def test_recovery_rejects_a_swapped_private_journal_symlink(
    promotion_fixture: PromotionFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))

    def crash_after_check(
        _instance: MemoryPromotionService, _plan: object, _check_result: object
    ) -> object:
        raise KeyboardInterrupt("simulated process termination")

    monkeypatch.setattr(MemoryPromotionService, "_insert_receipt", crash_after_check)
    with pytest.raises(KeyboardInterrupt):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    journal = next((service.index.paths.directory / "promotion-journal").glob("*.json"))
    replacement = journal.with_suffix(".replacement")
    journal.replace(replacement)
    journal.symlink_to(replacement)
    monkeypatch.undo()
    with pytest.raises(MemoryPromotionRecoveryRequiredError, match="symlink"):
        _service(promotion_fixture).apply(plan, confirmation_digest=plan.plan_digest)


@pytest.mark.parametrize(
    ("phase", "missing_field", "message"),
    (
        ("checked", "check_result", "no strict-check result"),
        ("receipt_committed", "receipt_id", "incomplete receipt bindings"),
        ("committed", "receipt_id", "incomplete receipt bindings"),
        ("recovery_required", "recovery_error", "no recovery error"),
    ),
)
def test_journal_phase_without_its_durable_binding_blocks_recovery(
    promotion_fixture: PromotionFixture,
    monkeypatch: pytest.MonkeyPatch,
    phase: str,
    missing_field: str,
    message: str,
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))

    def crash_after_check(
        _instance: MemoryPromotionService, _plan: object, _check_result: object
    ) -> object:
        raise KeyboardInterrupt("simulated process termination")

    monkeypatch.setattr(MemoryPromotionService, "_insert_receipt", crash_after_check)
    with pytest.raises(KeyboardInterrupt):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    journal_path = next((service.index.paths.directory / "promotion-journal").glob("*.json"))
    journal: object = json.loads(journal_path.read_text(encoding="utf-8"))
    assert is_json_object(journal)
    journal["phase"] = phase
    journal.pop(missing_field)
    journal_path.write_text(json.dumps(journal), encoding="utf-8")
    journal_path.chmod(0o600)
    monkeypatch.undo()
    with pytest.raises(MemoryPromotionRecoveryRequiredError, match=message):
        _service(promotion_fixture).apply(plan, confirmation_digest=plan.plan_digest)


@pytest.mark.parametrize("version", [None, 2])
def test_journal_requires_the_supported_schema_version(
    promotion_fixture: PromotionFixture, monkeypatch: pytest.MonkeyPatch, version: int | None
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))

    def crash_after_check(
        _instance: MemoryPromotionService, _plan: object, _check_result: object
    ) -> object:
        raise KeyboardInterrupt("simulated process termination")

    monkeypatch.setattr(MemoryPromotionService, "_insert_receipt", crash_after_check)
    with pytest.raises(KeyboardInterrupt):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    journal_path = next((service.index.paths.directory / "promotion-journal").glob("*.json"))
    journal: object = json.loads(journal_path.read_text(encoding="utf-8"))
    assert is_json_object(journal)
    if version is None:
        journal.pop("schema_version")
    else:
        journal["schema_version"] = version
    journal_path.write_text(json.dumps(journal), encoding="utf-8")
    journal_path.chmod(0o600)
    monkeypatch.undo()
    with pytest.raises(MemoryPromotionRecoveryRequiredError, match="schema version"):
        _service(promotion_fixture).apply(plan, confirmation_digest=plan.plan_digest)


def test_pending_recovery_uses_original_profile_state_after_config_switch(
    promotion_fixture: PromotionFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))

    def crash_after_check(
        _instance: MemoryPromotionService, _plan: object, _check_result: object
    ) -> object:
        raise KeyboardInterrupt("simulated process termination")

    monkeypatch.setattr(MemoryPromotionService, "_insert_receipt", crash_after_check)
    with pytest.raises(KeyboardInterrupt):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    monkeypatch.undo()
    replacement_config = promotion_fixture.config_path.with_name("replacement-memory.toml")
    replacement_config.write_text(
        promotion_fixture.config_path.read_text(encoding="utf-8").replace(
            'state"', 'state-replacement"'
        ),
        encoding="utf-8",
    )
    replacement_config.chmod(0o600)
    config = load_memory_config(replacement_config)
    replacement_index = MemoryIndex(
        config, select_memory_profile(config, promotion_fixture.profile)
    )
    replacement_index.reindex(_Embedding())
    switched = MemoryPromotionService(
        repo=promotion_fixture.repo,
        index=replacement_index,
        current_repo_id=promotion_fixture.repo_id,
    )
    with pytest.raises(MemoryPromotionError, match="configuration changed"):
        switched.apply(plan, confirmation_digest=plan.plan_digest)
    assert not (promotion_fixture.repo / plan.destination).exists()


def test_pending_recovery_runs_before_a_different_profile_is_rejected(
    promotion_fixture: PromotionFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))

    def crash_after_check(
        _instance: MemoryPromotionService, _plan: object, _check_result: object
    ) -> object:
        raise KeyboardInterrupt("simulated process termination")

    monkeypatch.setattr(MemoryPromotionService, "_insert_receipt", crash_after_check)
    with pytest.raises(KeyboardInterrupt):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    monkeypatch.undo()
    alternate_config = promotion_fixture.config_path.with_name("alternate-profile.toml")
    alternate_config.write_text(
        promotion_fixture.config_path.read_text(encoding="utf-8").replace(
            "[profiles.owner]", "[profiles.alternate]"
        ),
        encoding="utf-8",
    )
    alternate_config.chmod(0o600)
    config = load_memory_config(alternate_config)
    alternate_index = MemoryIndex(config, select_memory_profile(config, "alternate"))
    alternate_index.reindex(_Embedding())
    alternate = MemoryPromotionService(
        repo=promotion_fixture.repo,
        index=alternate_index,
        current_repo_id=promotion_fixture.repo_id,
    )
    with pytest.raises(MemoryPromotionError, match="different memory profile"):
        alternate.apply(plan, confirmation_digest=plan.plan_digest)
    assert not (promotion_fixture.repo / plan.destination).exists()


def test_apply_reports_a_bounded_worktree_lock_conflict(
    promotion_fixture: PromotionFixture,
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))
    lock_path = promotion_fixture.repo / ".agent-practice-docs" / "memory-promotion.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        started = time.monotonic()
        with pytest.raises(MemoryPromotionError, match="worktree lock is busy"):
            service.apply(plan, confirmation_digest=plan.plan_digest)
        assert time.monotonic() - started < 6.0
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def test_worktree_lock_rejects_a_control_directory_symlink_without_external_write(
    promotion_fixture: PromotionFixture,
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))
    external = promotion_fixture.repo.parent / "external-lock-target"
    external.mkdir()
    control = promotion_fixture.repo / ".agent-practice-docs"
    assert not control.exists()
    control.symlink_to(external, target_is_directory=True)
    with pytest.raises(MemoryPromotionRecoveryRequiredError, match="control directory is unsafe"):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    assert not (external / "memory-promotion.lock").exists()


def test_apply_reports_a_bounded_profile_lock_conflict(
    promotion_fixture: PromotionFixture,
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))
    descriptor = os.open(service.index.paths.lock, os.O_RDWR)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        started = time.monotonic()
        with pytest.raises(MemoryStateBusyError, match="already running"):
            service.apply(plan, confirmation_digest=plan.plan_digest)
        assert time.monotonic() - started < 6.0
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)


def test_replaced_staging_path_blocks_recovery_without_deleting_publication(
    promotion_fixture: PromotionFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))

    def replace_stage_and_fail(instance: MemoryPromotionService) -> str:
        staging = tuple(
            (instance.repo / "docs/research/.agent-practice-docs-memory-promotion-staging").glob(
                "*.stage"
            )
        )
        assert len(staging) == 1
        staging[0].unlink()
        staging[0].write_text("substituted", encoding="utf-8")
        raise MemoryPromotionError("injected lexical failure")

    monkeypatch.setattr(MemoryPromotionService, "_run_lexical_strict_check", replace_stage_and_fail)
    with pytest.raises(MemoryPromotionRecoveryRequiredError, match="staging file identity changed"):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    published = promotion_fixture.repo / plan.destination
    assert published.exists()
    journals = tuple((service.index.paths.directory / "promotion-journal").glob("*.json"))
    assert len(journals) == 1
    assert json.loads(journals[0].read_text(encoding="utf-8"))["phase"] == "recovery_required"
    with pytest.raises(MemoryPromotionRecoveryRequiredError, match="manual recovery"):
        service.apply(plan, confirmation_digest=plan.plan_digest)


def test_receipt_idempotence_rejects_a_missing_publication(
    promotion_fixture: PromotionFixture,
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))
    receipt = service.apply(plan, confirmation_digest=plan.plan_digest)
    published = promotion_fixture.repo / plan.destination
    assert published.exists()
    published.unlink()
    with pytest.raises(MemoryPromotionError, match="does not exist"):
        service.apply(plan, confirmation_digest=plan.plan_digest)
    assert receipt.plan_digest == plan.plan_digest


def test_apply_rejects_a_self_consistent_forged_serialized_plan(
    promotion_fixture: PromotionFixture,
) -> None:
    service = _service(promotion_fixture)
    plan = service.plan(promotion_request_from_json(_request_json(promotion_fixture)))
    raw_payload: object = json.loads(promotion_plan_to_json(plan))
    assert is_json_object(raw_payload)
    payload: JsonObject = raw_payload
    forged_output = "---\nStatus: draft\n---\n\n# forged\n"
    payload["output"] = forged_output
    payload["output_hash"] = hashlib.sha256(forged_output.encode("utf-8")).hexdigest()
    digest_input = {
        key: value for key, value in payload.items() if key not in {"plan_digest", "output"}
    }
    payload["plan_digest"] = hashlib.sha256(
        json.dumps(digest_input, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        )
    ).hexdigest()
    forged = promotion_plan_from_json(json.dumps(payload))
    with pytest.raises(MemoryPromotionError, match="current canonical proposal"):
        service.apply(forged, confirmation_digest=forged.plan_digest)


@pytest.mark.parametrize("field", ["anchor_path", "approval_path"])
def test_promotion_rejects_non_governed_anchor_and_approval_paths(
    promotion_fixture: PromotionFixture, field: str
) -> None:
    request_value = json.loads(_request_json(promotion_fixture, status="active"))
    assert isinstance(request_value, dict)
    non_governed = promotion_fixture.repo / "README.md"
    non_governed.write_text(
        "---\nStatus: active\n---\n\n# Readme\n\n## Agent Index\n\n- **Status:** active\n",
        encoding="utf-8",
    )
    request_value[field] = "README.md"
    if field == "anchor_path":
        request_value["approval_path"] = "docs/approval.md"
    else:
        request_value["anchor_path"] = "docs/context/intent-map.md"
    with pytest.raises(MemoryPromotionError, match="governed document"):
        _service(promotion_fixture).plan(promotion_request_from_json(json.dumps(request_value)))


def test_cli_and_mcp_promotion_plan_apply_share_the_real_service(
    promotion_fixture: PromotionFixture,
) -> None:
    request_json = _request_json(promotion_fixture)
    base = (
        "--repo",
        str(promotion_fixture.repo),
        "--profile",
        promotion_fixture.profile,
        "--config",
        str(promotion_fixture.config_path),
    )
    cli_plan = _cli_payload("memory", "promote", "plan", "--request-json", request_json, *base)
    assert cli_plan["ok"] is True
    plan = _object(cli_plan["result"])
    plan_json = json.dumps(plan)
    mcp = build_server(promotion_fixture.repo)
    mcp_plan = _mcp_payload(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_memory_promote_plan",
                {
                    "request_json": request_json,
                    "profile": promotion_fixture.profile,
                    "config": str(promotion_fixture.config_path),
                    "repo": str(promotion_fixture.repo),
                },
            )
        )
    )
    assert mcp_plan == cli_plan
    cli_apply = _cli_payload(
        "memory",
        "promote",
        "apply",
        "--plan-json",
        plan_json,
        "--confirmation-digest",
        _string(plan["plan_digest"]),
        *base,
    )
    assert cli_apply["ok"] is True
    mcp_apply = _mcp_payload(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_memory_promote_apply",
                {
                    "plan_json": plan_json,
                    "confirmation_digest": _string(plan["plan_digest"]),
                    "profile": promotion_fixture.profile,
                    "config": str(promotion_fixture.config_path),
                    "repo": str(promotion_fixture.repo),
                },
            )
        )
    )
    assert mcp_apply == cli_apply


def _cli_payload(*arguments: str) -> JsonObject:
    result = _RUNNER.invoke(app, list(arguments))
    assert result.exit_code == 0, result.output
    loaded: object = json.loads(result.output)
    assert is_json_object(loaded)
    return loaded


def _mcp_payload(raw: object) -> JsonObject:
    encoded: object = json.loads(json.dumps(raw, default=_mcp_default))
    assert is_json_value(encoded)
    if isinstance(encoded, list):
        assert len(encoded) == 2
        contents = _json_list(encoded[0])
        assert len(contents) == 1
        text = _json_string(contents[0])
        payload: object = json.loads(text)
    else:
        payload = encoded.get("result", encoded) if is_json_object(encoded) else encoded
    assert is_json_object(payload)
    return payload


def _mcp_default(value: object) -> str:
    if isinstance(value, TextContent):
        return value.text
    raise TypeError(f"unsupported MCP result value: {type(value).__name__}")


def _object(value: JsonValue) -> JsonObject:
    assert is_json_object(value)
    return value


def _json_list(value: JsonValue) -> list[JsonValue]:
    assert isinstance(value, list)
    return value


def _json_string(value: JsonValue) -> str:
    assert isinstance(value, str)
    return value


def _string(value: JsonValue) -> str:
    assert isinstance(value, str)
    return value
