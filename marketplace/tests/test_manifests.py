"""Validate both plugin.json manifests for the writing-docs plugin."""

from __future__ import annotations

import pytest
from writing_plugin_support import PLUGIN_DIR, load_json

from agent_practice_docs.core.type_defs import is_object


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_manifest(host: str) -> None:
    path = PLUGIN_DIR / f".{host}-plugin" / "plugin.json"
    assert path.exists(), f"missing {path}"
    data = load_json(path)
    assert data.get("name") == "writing-docs", "name must be writing-docs"
    assert data.get("skills") == "./skills/", "skills must be ./skills/"
    assert data.get("version") == "0.3.0"
    description = data.get("description")
    assert isinstance(description, str)
    assert "author" in description.lower()
    assert "lightweight substantive review" in description.lower()
    assert "mcpServers" not in data, "skills-only plugin must NOT declare mcpServers"
    if host == "codex":
        iface = data.get("interface")
        assert is_object(iface), "codex manifest must carry an interface block"
        assert iface.get("category") == "Developer Tools", (
            "codex interface.category must be Developer Tools"
        )
        assert iface.get("displayName"), "codex interface.displayName required"


def test_host_manifests_keep_versions_in_sync() -> None:
    versions = {
        load_json(PLUGIN_DIR / f".{host}-plugin" / "plugin.json")["version"]
        for host in ("claude", "codex")
    }
    assert versions == {"0.3.0"}


def test_portable_package_cannot_duplicate_personal_hooks_or_defaults() -> None:
    for host in ("codex", "claude"):
        manifest = load_json(PLUGIN_DIR / f".{host}-plugin" / "plugin.json")
        assert "hooks" not in manifest
        assert "outputStyles" not in manifest
    for directory in ("hooks", "output-styles", "instructions"):
        assert not (PLUGIN_DIR / directory).exists()
