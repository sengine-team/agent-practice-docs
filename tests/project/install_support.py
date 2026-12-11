"""Paths, pins and fake host CLIs shared by the install and plugin build tests."""

from __future__ import annotations

import os
import shutil
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

_POSIX_SHELL_TOOLS = (
    "bash",
    "sh",
    "env",
    "sed",
    "head",
    "tr",
    "grep",
    "cat",
    "mkdir",
    "mktemp",
    "chmod",
    "mv",
    "rm",
    "cp",
    "ln",
    "cmp",
    "dirname",
    "basename",
    "uname",
    "tee",
)


def minimal_shell_path(tmp_path: Path, *prepend: Path, extra_commands: tuple[str, ...] = ()) -> str:
    """Build a PATH with standard shell utilities only, never exposing /usr/bin directly.

    Systems that package host CLIs under /usr/bin (such as /usr/bin/codex) break tests
    that put ``/usr/bin:/bin`` on PATH expecting a host CLI to be missing, and can cause
    install.sh to invoke the real host CLI. Symlinking only the required POSIX tools keeps
    those tests isolated from system-installed host CLIs.
    """
    posix_dir = tmp_path / "_posix_bin"
    posix_dir.mkdir(exist_ok=True)
    for tool in (*_POSIX_SHELL_TOOLS, *extra_commands):
        link = posix_dir / tool
        if link.exists() or link.is_symlink():
            continue
        found = shutil.which(tool)
        if found is None:
            continue
        link.symlink_to(Path(found).resolve())
    return os.pathsep.join([*(str(entry) for entry in prepend), str(posix_dir)])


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
                'if [ "$1 $2 $3 $4" = "plugin marketplace list --json" ]; then',
                "  printf '%s' '[]'",
                "  exit 0",
                "fi",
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
