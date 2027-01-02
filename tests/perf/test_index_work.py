"""Deterministic work-count tests for cold, warm, and incremental index builds."""

from __future__ import annotations

from tests.perf.index_work import DEFAULT_DOC_COUNT, DEFAULT_REF_COUNT, measure


def test_index_work_counts_cold_warm_and_single_edit() -> None:
    counts = measure()

    # Cold counters must observe real work before warm zero counts can be trusted.
    assert counts["cold.parse_markdown"] == DEFAULT_DOC_COUNT
    assert counts["cold.reference_scans"] == DEFAULT_REF_COUNT
    assert counts["cold.sqlite_writes"] > 0
    assert counts["cold.sqlite_reads"] > 0

    # Warm unchanged build skips all Markdown parses, reference scans, and SQLite writes.
    assert counts["warm.parse_markdown"] == 0
    assert counts["warm.reference_scans"] == 0
    assert counts["warm.sqlite_writes"] == 0

    # Editing one document reparses only that document and rescans zero reference sources.
    assert counts["edit_one.parse_markdown"] == 1
    assert counts["edit_one.reference_scans"] == 0
    assert counts["edit_one.sqlite_writes"] > 0


def test_index_work_fault_injection_detects_cache_bypass() -> None:
    faulted = measure(doc_count=20, ref_count=4, disable_warm_cache=True)

    assert faulted["cold.parse_markdown"] == 20
    assert faulted["warm.parse_markdown"] == 20
    assert faulted["warm.reference_scans"] == 4
    assert faulted["warm.sqlite_writes"] > 0
