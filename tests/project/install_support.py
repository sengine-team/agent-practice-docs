"""Paths, pins and fake host CLIs shared by the install and plugin build tests."""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


PROJECT_VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
    "version"
]


CODEX_PLUGIN_LIST_TEMPLATE = """Marketplace `agent-practice-docs-{mode}`
/somewhere/.agents/plugins/marketplace.json

PLUGIN                     STATUS              VERSION  PATH
agent-practice-docs@agent-practice-docs-{mode}   installed, enabled  0.0.0    /somewhere/plugins/agent-practice-docs
"""


CLAUDE_PLUGIN_LIST_TEMPLATE = """Installed plugins:

  \u276f agent-practice-docs@agent-practice-docs-{mode}
    Version: 0.0.0
    Scope: user
    Status: ✔ enabled
"""


def fake_host_cli_with_plugin_list(path: Path, log_path: Path, plugin_list: str) -> None:
    list_file = path.parent / f"{path.name}-plugin-list.txt"
    list_file.write_text(plugin_list, encoding="utf-8")
    path.write_text(
        "\n".join(
            [
                "#!/usr/bin/env sh",
                f"printf '%s\\n' \"$*\" >> {str(log_path)!r}",
                'if [ "$1 $2" = "plugin list" ]; then',
                f"  cat {str(list_file)!r}",
                "fi",
                "exit 0",
                "",
            ]
        ),
        encoding="utf-8",
    )
    path.chmod(0o755)


def fake_bridge_wrapper(path: Path, log_path: Path) -> None:
    path.write_text(
        "\n".join(
            [
                "#!/usr/bin/env sh",
                f"printf '%s\\n' \"$*\" >> {str(log_path)!r}",
                "exit 0",
                "",
            ]
        ),
        encoding="utf-8",
    )
    path.chmod(0o755)
