"""Memory promotion strict checks, crash recovery, journals and locks."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict

import pytest

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.discover import (
    DocScope,
    discover_docs,
)
from agent_practice_docs.core.type_defs import is_json_object
from agent_practice_docs.memory.config import load_memory_config, select_memory_profile
from agent_practice_docs.memory.search.store import MemoryIndex
from agent_practice_docs.memory.state import MemoryStateBusyError, open_memory_connection
from agent_practice_docs.workflows.promotion import (
    MemoryPromotionError,
    MemoryPromotionRecoveryRequiredError,
    MemoryPromotionService,
    PromotionReceipt,
    promotion_request_from_json,
)
from tests.workflows.promotion.promotion_support import PromotionFixture
from tests.workflows.promotion.promotion_support import StubEmbedding as _Embedding
from tests.workflows.promotion.promotion_support import promotion_service as _service
from tests.workflows.promotion.promotion_support import request_json as _request_json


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
            DocScope(config.roots, include=config.include, exclude=config.exclude),
            config.mode,
            include_untracked=config.index_untracked,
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
    [
        ("checked", "check_result", "no strict-check result"),
        ("receipt_committed", "receipt_id", "incomplete receipt bindings"),
        ("committed", "receipt_id", "incomplete receipt bindings"),
        ("recovery_required", "recovery_error", "no recovery error"),
    ],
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
    import fcntl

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
    import fcntl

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
