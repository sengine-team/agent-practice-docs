"""Structural smoke test for governance skills (spec §9 contracts)."""

from pathlib import Path


def test_skills_present_and_substantive():
    root = Path(__file__).resolve().parent.parent
    skills = root / "skills"

    assert not (skills / "spec-retirer" / "SKILL.md").exists()

    dr = (skills / "doc-retirer" / "SKILL.md").read_text().lower()
    assert "kind=spec" in dr
    assert "adversarial" in dr  # refuses spec retirement without adversarial review (§9)
    assert "tombstone" in dr  # writes a tombstone
    assert "doc_neighbors" in dr or "link-impact" in dr  # inbound-ref check before delete
    assert "evidence" in dr  # architecture promotion cites evidence
    assert "what do we keep" in dr
    assert "abandonment_candidate" in dr
    assert "refresh" in dr and "last_verified" in dr  # still-active outcome
    assert "needs-owner-decision" in dr  # uncertain routing

    dc = (skills / "doc-cleanup" / "SKILL.md").read_text().lower()
    assert "mechanical cleanup" in dc
    assert "do not retire" in dc
    assert "use `doc-retirer`" in dc

    cc = (skills / "context-curator" / "SKILL.md").read_text().lower()
    assert "dirty" in cc and "docgraph" in cc  # dirty-state check + docgraph-driven detection
    assert "spec-retirer" not in cc
    assert "doc-retirer" in cc and "kind=spec" in cc

    ad = (skills / "superpowers-adapter" / "SKILL.md").read_text().lower()
    assert "preflight" in ad and "postflight" in ad

    dm = (skills / "doc-migrator" / "SKILL.md").read_text().lower()
    assert "migration manifest" in dm
    assert "legacy_unverified" in dm
    assert "doc-retirer" in dm and "context-curator" in dm
    assert "needs-owner-decision" in dm
    assert "read-only planning mode" in dm
    assert "do not edit, retire, or delete docs" in dm
    assert "only edit the legacy doc's metadata" in dm
    assert "runbook or owner explicitly" in dm
    assert "needs-owner-decision" in dm and "intent-map state" in dm
    assert "respect `doc-retirer` refusal rules" in dm
    assert "final issue count" in dm
    assert "incomplete migration" in dm
    # Fan-out execution model (2026-06-25 doc-migrator-fanout-design): the
    # read-only analyzer fans out per doc; writes stay serial; cross-references
    # subagent-driven-development.
    assert "analyzer" in dm and "fan out" in dm
    assert "subagent-driven-development" in dm

    sr = (skills / "status-reconciler" / "SKILL.md").read_text().lower()
    assert "field_conflict" in sr
    assert "resolved_value" in sr  # constrained to declared values or null
    assert "needs-owner-decision" in sr  # non-status routing
    assert "decisions.md" in sr  # originals preserved on every resolution
    assert "isolated worktree" in sr  # write-safety

    ud = (skills / "using-docgraph" / "SKILL.md").read_text().lower()
    assert "docgraph.md" in ud
    assert "docgraph.toml" in ud
    assert "mcp" in ud and "docgraph check" in ud

    root_docgraph = (root / "DOCGRAPH.md").read_text().lower()
    assert "spec-retirer" not in root_docgraph
    assert "doc-retirer" in root_docgraph


def test_conformance_migration_profile_present():
    """D6 conformance-migration profile ships inside doc-migrator (spec P4)."""
    root = Path(__file__).resolve().parent.parent
    dm = (root / "skills" / "doc-migrator" / "SKILL.md").read_text().lower()

    assert "### conformance migration (missing_section)" in dm
    # Findings are the queue; hand-lists are forbidden.
    assert "missing_section" in dm and "never a hand-list" in dm
    assert 'types=["missing_section"]' in dm
    # Analyzer fan-out proposes minimal stubs; writes stay serial + gated.
    assert "minimal conforming edit" in dm
    assert "section stub" in dm
    assert "single-writer" in dm
    assert "human-gated per batch" in dm
    assert "reindex barrier" in dm
    # Truthfulness rule: no invented content to satisfy a heading.
    assert "do not invent" in dm
    # Lock-in: per-repo opt-in to error severity with carve-outs.
    assert "required_section_live_status_severity" in dm
    assert "required_section_exclude" in dm
    assert "carve-out" in dm
    assert "would_block_strict" in dm


def test_context_budget_discipline_guidance_present():
    """Token-efficient summary mode guidance ships in the relevant skills + DOCGRAPH.md."""
    root = Path(__file__).resolve().parent.parent
    skills = root / "skills"

    ad = (skills / "superpowers-adapter" / "SKILL.md").read_text().lower()
    ud = (skills / "using-docgraph" / "SKILL.md").read_text().lower()
    docgraph_md = (root / "DOCGRAPH.md").read_text().lower()

    for text in (ad, ud, docgraph_md):
        assert "context budget" in text
        assert 'view="compact"' in text
        assert "limit=3" in text
        assert 'body_mode="agent_index+headings"' in text
        assert 'body_mode="section"' in text
        assert "max_chars" in text

    # The adapter must keep mandatory governance reads intact alongside the budget.
    assert "current-state.md" in ad
    # A skill MAY widen the limit for inherently broad sweeps (D4).
    assert "widen" in ad or "broad" in ad
