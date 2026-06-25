"""Structural smoke test for governance skills (spec §9 contracts)."""

from pathlib import Path


def test_skills_present_and_substantive():
    skills = Path(__file__).resolve().parent.parent / "skills"

    sr = (skills / "spec-retirer" / "SKILL.md").read_text().lower()
    assert "adversarial" in sr  # refuses without an adversarial-review record (§9)
    assert "tombstone" in sr  # writes a tombstone
    assert "doc_neighbors" in sr or "link-impact" in sr  # inbound-ref check before delete
    assert "evidence" in sr  # architecture promotion cites evidence

    cc = (skills / "context-curator" / "SKILL.md").read_text().lower()
    assert "dirty" in cc and "docgraph" in cc  # dirty-state check + docgraph-driven detection

    ad = (skills / "superpowers-adapter" / "SKILL.md").read_text().lower()
    assert "preflight" in ad and "postflight" in ad

    dm = (skills / "doc-migrator" / "SKILL.md").read_text().lower()
    assert "migration manifest" in dm
    assert "legacy_unverified" in dm
    assert "spec-retirer" in dm and "context-curator" in dm
    assert "needs-owner-decision" in dm
    assert "read-only planning mode" in dm
    assert "do not edit, retire, or delete docs" in dm
    assert "only edit the legacy doc's metadata" in dm
    assert "runbook or owner explicitly" in dm
    assert "needs-owner-decision" in dm and "intent-map state" in dm
    assert "respect `spec-retirer` refusal rules" in dm
    assert "final issue count" in dm
    assert "incomplete migration" in dm

    ud = (skills / "using-docgraph" / "SKILL.md").read_text().lower()
    assert "docgraph.md" in ud
    assert "docgraph.toml" in ud
    assert "mcp" in ud and "docgraph check" in ud
