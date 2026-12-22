"""Validate the readability-editor agent ships in both Claude and Codex form."""

from __future__ import annotations

from writing_plugin_support import AGENTS_DIR, frontmatter, load_toml

AGENT = "readability-editor"
# Codex counterpart to the Claude agent's `model: sonnet` tier alias.
CODEX_MODEL = "gpt-5.6-terra"


def test_claude_agent_exists_and_named() -> None:
    md = AGENTS_DIR / f"{AGENT}.md"
    assert md.exists(), f"missing {md}"
    fm = frontmatter(md)
    assert fm.get("name") == AGENT, "claude agent name must match filename"
    assert fm.get("tools"), "claude agent must declare tools"


def test_claude_agent_can_edit() -> None:
    fm = frontmatter(AGENTS_DIR / f"{AGENT}.md")
    tools = fm.get("tools", "")
    assert "Edit" in tools or "Write" in tools, "editor agent needs Edit/Write to rewrite files"


def test_codex_agent_exists_and_parses() -> None:
    toml_path = AGENTS_DIR / f"{AGENT}.toml"
    assert toml_path.exists(), f"missing {toml_path}"
    data = load_toml(toml_path)
    assert data.get("name") == AGENT, "codex agent name must match filename"
    instructions = data.get("developer_instructions")
    assert isinstance(instructions, str), "codex agent needs a developer_instructions string"
    assert instructions.strip(), "codex agent developer_instructions must be non-empty"


def test_codex_agent_can_write_and_pins_both_tier_and_effort() -> None:
    data = load_toml(AGENTS_DIR / f"{AGENT}.toml")
    assert data.get("sandbox_mode") == "workspace-write", "editor must be able to write files"
    assert data.get("model_reasoning_effort"), "pin reasoning effort for a careful rewrite"
    assert data.get("model") == CODEX_MODEL, (
        f"pin the mid tier explicitly; without it Codex falls through to the "
        f"session flagship, and the `gpt-5.6` alias routes to Sol. "
        f"got {data.get('model')!r}"
    )


def test_both_forms_describe_the_same_agent() -> None:
    md_fm = frontmatter(AGENTS_DIR / f"{AGENT}.md")
    toml_data = load_toml(AGENTS_DIR / f"{AGENT}.toml")
    assert md_fm.get("name") == toml_data.get("name") == AGENT


def test_both_forms_preserve_the_combined_authority_contract() -> None:
    texts = [
        (AGENTS_DIR / f"{AGENT}.md").read_text(encoding="utf-8"),
        str(load_toml(AGENTS_DIR / f"{AGENT}.toml")["developer_instructions"]),
    ]
    for text in texts:
        for phrase in (
            "Superpowers",
            "agent-practice-docs",
            "combined frozen contract",
            "plan headers",
            "blockquotes",
            "checkbox",
            "task structure",
            "workflow instructions",
            "leave the affected content unchanged",
        ):
            assert phrase in text, f"agent form missing {phrase}"


def test_both_forms_reserve_rewrites_for_long_form_prose() -> None:
    texts = [
        (AGENTS_DIR / f"{AGENT}.md").read_text(encoding="utf-8"),
        str(load_toml(AGENTS_DIR / f"{AGENT}.toml")["developer_instructions"]),
    ]
    for text in texts:
        assert "long-form human prose" in text
        assert "ineligible" in text
