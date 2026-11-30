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
    assert (
        "dirty" in cc and "agent-practice-docs" in cc
    )  # dirty-state check + agent-practice-docs-driven detection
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

    ud = (skills / "using-agent-practice-docs" / "SKILL.md").read_text().lower()
    assert "agent-practice-docs.md" in ud
    assert "agent-practice-docs.toml" in ud
    assert "mcp" in ud and "agent-practice-docs check" in ud

    root_agent_practice_docs = (root / "AGENT-PRACTICE-DOCS.md").read_text().lower()
    assert "spec-retirer" not in root_agent_practice_docs
    assert "doc-retirer" in root_agent_practice_docs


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


def test_using_agent_practice_docs_states_deferred_tool_discovery_gate():
    """Contract: docs/architecture/mcp-cli-parity.md (deferred tool discovery).

    The skill must require a deferred-catalog lookup before an agent may treat
    an initially hidden agent-practice-docs MCP tool as unavailable, name both hosts'
    discovery surfaces, and order discovery before CLI fallback.
    """
    root = Path(__file__).resolve().parent.parent
    raw = (root / "skills" / "using-agent-practice-docs" / "SKILL.md").read_text().lower()
    ud = " ".join(raw.split())  # collapse line wraps so phrases can span lines

    # Both host discovery surfaces are named.
    assert "tool_search" in ud  # Codex
    assert "toolsearch" in ud  # Claude

    # Absence from the initial catalog is not evidence of unavailability.
    assert "initial tool catalog" in ud
    assert "not evidence" in ud

    # The gate is explicitly ordered: visible MCP first, then deferred
    # discovery, then CLI fallback only once discovery fails.
    assert "already visible, call them directly" in ud
    assert "search the host's deferred tool catalog" in ud
    assert "fall back to the `agent-practice-docs` cli only when discovery" in ud

    # Discovery names a capability, not one tool: the Codex execution
    # wrapper's `ALL_TOOLS` array is a named mechanism alongside `tool_search`.
    assert "all_tools" in ud

    # The troubleshooting section applies only after discovery fails, not on
    # initial invisibility alone.
    assert "reach for this section only after step 2 of the discovery gate" in ud


def test_using_agent_practice_docs_states_absent_agent_practice_docs_md_fallback():
    """Contract: AGENT-PRACTICE-DOCS.md fallback rule, mirrored in skills/using-agent-practice-docs/SKILL.md.

    The skill must not silently no-op rule loading when `AGENT-PRACTICE-DOCS.md` is
    absent; it must degrade to `agent-practice-docs.toml` + the delegating host file, and
    to the issues README/TEMPLATE + docs/context/ set for authoring shape.
    """
    root = Path(__file__).resolve().parent.parent
    raw = (root / "skills" / "using-agent-practice-docs" / "SKILL.md").read_text().lower()
    ud = " ".join(raw.split())  # collapse line wraps so phrases can span lines

    assert "if `agent-practice-docs.md` is absent, do not skip rule-loading" in ud
    assert "agent-practice-docs.toml" in ud
    assert "agents.md" in ud and "claude.md" in ud and "codex.md" in ud
    assert "docs/issues/readme.md" in ud
    assert "docs/issues/template.md" in ud
    assert "docs/context/" in ud


def test_context_budget_discipline_guidance_present():
    """Token-efficient summary mode guidance ships in the relevant skills + AGENT-PRACTICE-DOCS.md."""
    root = Path(__file__).resolve().parent.parent
    skills = root / "skills"

    ad = (skills / "superpowers-adapter" / "SKILL.md").read_text().lower()
    ud = (skills / "using-agent-practice-docs" / "SKILL.md").read_text().lower()
    agent_practice_docs_md = (root / "AGENT-PRACTICE-DOCS.md").read_text().lower()

    for text in (ad, ud, agent_practice_docs_md):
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


def test_cleanup_offers_retirement_behind_user_question():
    """Cleanup and curation offer found retirement candidates as a multiple-choice
    question; doc-retirer runs only on the user's answer (2026-11-27)."""
    root = Path(__file__).resolve().parent.parent
    skills = root / "skills"

    def text(path: Path) -> str:
        return " ".join(path.read_text().lower().split())

    dr = text(skills / "doc-retirer" / "SKILL.md")
    assert "## retirement offer after cleanup" in dr
    assert "multiple-choice question" in dr
    assert "askuserquestion" in dr and "numbered list" in dr
    assert "retire all listed" in dr and "choose which" in dr and "skip for now" in dr
    assert "never retire without the user's answer" in dr
    assert "can-retire" in dr and "superseded" in dr

    for name in ("doc-cleanup", "context-curator", "superpowers-adapter"):
        body = text(skills / name / "SKILL.md")
        assert "retirement offer after cleanup" in body, name

    # The adapter asks before retiring the session's own implemented spec.
    ad = text(skills / "superpowers-adapter" / "SKILL.md")
    assert "ask the user before retiring it" in ad
    assert "never retire it without the user's answer" in ad

    # doc-cleanup still never retires on its own.
    assert "do not retire" in text(skills / "doc-cleanup" / "SKILL.md")

    root_agent_practice_docs = text(root / "AGENT-PRACTICE-DOCS.md")
    assert "multiple-choice question" in root_agent_practice_docs
