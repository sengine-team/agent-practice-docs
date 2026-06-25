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

    ud = (skills / "using-docgraph" / "SKILL.md").read_text().lower()
    assert "docgraph.md" in ud
    assert "docgraph.toml" in ud
    assert "mcp" in ud and "docgraph check" in ud

    root_docgraph = (root / "DOCGRAPH.md").read_text().lower()
    assert "spec-retirer" not in root_docgraph
    assert "doc-retirer" in root_docgraph
