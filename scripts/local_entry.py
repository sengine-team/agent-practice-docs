"""Install the local CLI link or print the ACP entry for the same runtime."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from scripts.plugin_build.plugin_runtime import (
    LOCAL_BIN_DIR_ENV,
    PLUGIN_NAME,
    RUNTIME_MARKER,
    RUNTIME_ROOT_ENV,
    local_entry_point,
    outside_checkout,
    resolve_tool_bin_dir,
)
from scripts.plugin_build.plugin_spec import ROOT


def _cli_link() -> Path:
    return outside_checkout(resolve_tool_bin_dir(None), ROOT.resolve()) / PLUGIN_NAME


def _install_link(link: Path, entry: Path) -> None:
    if link == entry:
        return
    link.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".agent-practice-docs.", dir=link.parent) as scratch:
        staged_link = Path(scratch) / link.name
        staged_link.symlink_to(entry)
        staged_link.replace(link)


def _remove_link(link: Path, local_bin_dir: str | None) -> None:
    if not link.is_symlink():
        return
    target = link.resolve()
    override = Path(local_bin_dir).expanduser() / PLUGIN_NAME if local_bin_dir else None
    if (target.parent.parent / RUNTIME_MARKER).is_file() or (
        override is not None and target == override.resolve()
    ):
        link.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "uninstall", "acp"))
    args = parser.parse_args()
    local_bin_dir = os.environ.get(LOCAL_BIN_DIR_ENV)
    runtime_root = os.environ.get(RUNTIME_ROOT_ENV)
    try:
        if args.action == "uninstall":
            _remove_link(_cli_link(), local_bin_dir)
            return 0
        link = _cli_link() if args.action == "install" else None
        entry = local_entry_point(ROOT, local_bin_dir, runtime_root)
        if not os.access(entry, os.X_OK):
            raise ValueError(f"local-mode entry point is not executable: {entry}")
        if link is None:
            print(
                json.dumps({"name": PLUGIN_NAME, "command": str(entry), "args": ["mcp"], "env": []})
            )
        else:
            _install_link(link, entry)
            print(entry)
    except (OSError, ValueError) as exc:
        print(f"agent-practice-docs: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
