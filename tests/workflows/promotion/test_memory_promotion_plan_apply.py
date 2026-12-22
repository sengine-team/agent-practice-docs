"""Memory promotion plan and apply through the service, CLI and MCP."""

from __future__ import annotations

import asyncio
import hashlib
import json
import stat
from datetime import date
from pathlib import Path

import pytest
from mcp.types import TextContent
from typer.testing import CliRunner

from agent_practice_docs.core.type_defs import JsonObject, JsonValue, is_json_object, is_json_value
from agent_practice_docs.interfaces.cli import app
from agent_practice_docs.interfaces.mcp import build_server
from agent_practice_docs.workflows.promotion import (
    MemoryPromotionError,
    MemoryPromotionRecoveryRequiredError,
    promotion_plan_from_json,
    promotion_plan_to_json,
    promotion_request_from_json,
    render_promotion_output,
)
from tests.workflows.promotion.promotion_support import PromotionFixture
from tests.workflows.promotion.promotion_support import promotion_service as _service
from tests.workflows.promotion.promotion_support import request_json as _request_json

_RUNNER = CliRunner()


_CANONICAL_RELATES_PLACEHOLDER = "- **Relates to:** [<governed doc>](<relative/path.md>)"


_PROJECT_ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize(
    ("kind", "folder"),
    [("research", "research"), ("spec", "specs")],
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
    [("research", "research"), ("spec", "specs")],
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
