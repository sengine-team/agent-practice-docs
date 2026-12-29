from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if not __package__:  # run by path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.marketplace_hosts import claude, codex
from scripts.plugin_hosts import agy, grok

if TYPE_CHECKING:
    from collections.abc import Sequence

    from scripts.host_cli import Action, Host


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Register staged agent-practice plugins.")
    parser.add_argument("host", choices=("claude", "codex", "grok", "agy"))
    parser.add_argument("name")
    parser.add_argument("action", choices=("install", "uninstall"))
    parser.add_argument("target", type=Path)
    parser.add_argument("marketplace")
    parser.add_argument("other_marketplaces", nargs="*")
    args = parser.parse_args(argv)

    host: Host = args.host
    action: Action = args.action
    marketplaces = (args.marketplace, *args.other_marketplaces)
    if host == "claude":
        claude(action, args.name, args.target, marketplaces)
    elif host == "codex":
        codex(action, args.name, args.target, marketplaces)
    elif host == "grok":
        grok(action, args.name, args.target)
    else:
        agy(action, args.name, args.target)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as error:
        command = " ".join(error.cmd)
        print(f"Host command failed with exit code {error.returncode}: {command}", file=sys.stderr)
        raise SystemExit(error.returncode or 1) from error
    except RuntimeError as error:
        print(error, file=sys.stderr)
        raise SystemExit(1) from error
