from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tests.project.install_support import minimal_shell_path

ROOT = Path(__file__).resolve().parents[3]
MARKETPLACE = ROOT / "marketplace"
PLUGIN = MARKETPLACE / "plugins" / "writing-docs"
EDITOR = Path("agents/readability-editor.toml")


def install(host: str, profile: Path) -> subprocess.CompletedProcess[str]:
    # All host commands go to a recorder. A call to uv or another installer fails.
    return subprocess.run(
        [str(ROOT / "install.sh"), "writing-docs", "--host", host],
        cwd=profile,
        env={
            "HOME": str(profile),
            "TMPDIR": str(profile),
            "CODEX_HOME": str(profile / "codex home"),
            "PATH": minimal_shell_path(profile, profile, extra_commands=("python3",)),
        },
        text=True,
        capture_output=True,
        check=False,
    )


@pytest.mark.parametrize("host", ["claude", "codex", "grok"])
def test_standalone_install_calls_only_selected_host(tmp_path: Path, host: str) -> None:
    cli = tmp_path / host
    cli.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$@" >> "$HOME/calls"\n'
        'if [ "$1 $2 $3 $4" = "plugin marketplace list --json" ]; then printf "%s" "[]"; fi\n'
        'if [ "$1 $2 $3" = "plugin list --json" ]; then cat "$HOME/inventory"; fi\n'
        'if [ "$1 $2 $3" = "plugin uninstall writing-docs" ]; then printf "%s" "[]" > "$HOME/inventory"; fi\n'
        'if [ "$1 $2 $3" = "mcp list --json" ]; then printf "%s" "[]"; fi\n'
    )
    cli.chmod(0o755)
    inventory = tmp_path / "inventory"
    inventory.write_text("[]")
    instructions = tmp_path / ".claude" / "CLAUDE.md"
    instructions.parent.mkdir()
    instructions.write_bytes(b"my personal instructions\n")
    result = install(host, tmp_path)
    assert result.returncode == 0, result.stderr
    calls = (tmp_path / "calls").read_text().splitlines()
    selector = "writing-docs@agent-practice-docs-writing"
    expected = {
        "codex": [
            "plugin",
            "marketplace",
            "list",
            "--json",
            "plugin",
            "marketplace",
            "add",
            str(MARKETPLACE),
            "plugin",
            "add",
            selector,
        ],
        "claude": [
            "plugin",
            "marketplace",
            "list",
            "--json",
            "plugin",
            "marketplace",
            "add",
            str(MARKETPLACE),
            "--scope",
            "user",
            "plugin",
            "list",
            "plugin",
            "install",
            selector,
            "--scope",
            "user",
        ],
    }
    if host == "grok":
        assert calls[:3] == ["plugin", "list", "--json"]
        assert calls[-4:] == ["plugin", "install", str(PLUGIN), "--trust"]
    else:
        assert calls == expected[host]
    profile = tmp_path / "codex home" / EDITOR
    if host == "codex":
        assert profile.read_bytes() == (PLUGIN / EDITOR).read_bytes()
        assert install(host, tmp_path).returncode == 0
    else:
        assert not profile.exists()
    if host == "grok":
        log = tmp_path / "calls"
        log.write_text("")
        entry = {"name": "writing-docs", "source": str(PLUGIN)}
        inventory.write_text(json.dumps([entry]))
        assert install(host, tmp_path).returncode == 0
        commands = log.read_text().splitlines()
        assert commands[-4:] == ["plugin", "install", str(PLUGIN), "--trust"]
        assert "plugin uninstall writing-docs --keep-data" in " ".join(commands)
        log.write_text("")
        entry["source"] = str(tmp_path / "other provider")
        inventory.write_text(json.dumps([entry]))
        assert install(host, tmp_path).returncode == 0
        commands = log.read_text().splitlines()
        assert commands[-4:] == ["plugin", "install", str(PLUGIN), "--trust"]
        assert "plugin uninstall writing-docs --keep-data" in " ".join(commands)
    assert instructions.read_bytes() == b"my personal instructions\n"


def test_custom_editor_stops_before_host_registration(tmp_path: Path) -> None:
    profile = tmp_path / "codex home" / EDITOR
    profile.parent.mkdir(parents=True)
    profile.write_bytes(b"my customized editor\n")
    cli = tmp_path / "codex"
    cli.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    cli.chmod(0o755)
    result = install("codex", tmp_path)
    assert result.returncode != 0
    assert "Resolve the existing Codex editor profile" in result.stderr
    assert profile.read_bytes() == b"my customized editor\n"


@pytest.mark.parametrize("validation_status", [0, 1])
def test_agy_installs_only_validated_payload(tmp_path: Path, validation_status: int) -> None:
    cli = tmp_path / "agy"
    cli.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$@" >> "$HOME/calls"\n'
        'if [ "$1 $2" = "plugin validate" ]; then\n'
        '    cp -R "$3" "$HOME/payload"\n'
        f"    exit {validation_status}\n"
        "fi\n"
    )
    cli.chmod(0o755)
    result = install("agy", tmp_path)
    assert result.returncode == validation_status, result.stderr
    calls = (tmp_path / "calls").read_text().splitlines()
    stage = calls[2]
    expected = ["plugin", "validate", stage, "--strict"]
    if validation_status == 0:
        expected.extend(["plugin", "install", stage])
    assert calls == expected
    assert not Path(stage).exists()
    payload = tmp_path / "payload"
    manifest = json.loads((payload / ".antigravity-plugin/plugin.json").read_bytes())
    assert manifest == json.loads((PLUGIN / ".claude-plugin/plugin.json").read_bytes())
    assert sorted(p.name for p in (payload / "skills").iterdir()) == [
        "edit-for-readability",
        "write-readably",
    ]
    source = (PLUGIN / "agents/readability-editor.md").read_text()
    host_copy = (payload / "agents/readability-editor.md").read_text()
    metadata, body = host_copy.split("\n---\n", 1)
    assert "tools: [Read, Grep, Glob, Edit, Write]" in metadata
    assert "model: inherit" in metadata
    assert body == source.split("\n---\n", 1)[1]
    for name in ("review-policy.json", "LICENSE", "NOTICE"):
        assert (payload / name).read_bytes() == (PLUGIN / name).read_bytes()
