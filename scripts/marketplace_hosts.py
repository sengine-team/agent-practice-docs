"""Register and remove staged plugins on hosts that install through marketplaces."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from scripts import host_cli

if TYPE_CHECKING:
    from pathlib import Path

    from scripts.host_cli import Action, MarketplaceEntry


def claude(action: Action, name: str, target: Path, marketplaces: tuple[str, ...]) -> None:
    entries = host_cli.marketplaces("claude")
    if action == "uninstall":
        for marketplace in marketplaces:
            _remove_claude_marketplace(entries, name, marketplace)
        return

    _remove_other_marketplaces("claude", entries, name, marketplaces[1:])
    primary = marketplaces[0]
    entry = entries.get(primary)
    if entry is not None and host_cli.marketplace_path(entry) == target.resolve():
        host_cli.run("claude", "plugin", "marketplace", "update", primary)
    else:
        _remove_claude_marketplace(entries, name, primary)
        host_cli.run("claude", "plugin", "marketplace", "add", str(target), "--scope", "user")
    selector = f"{name}@{primary}"
    if _claude_plugin_is_installed(selector):
        host_cli.run("claude", "plugin", "update", selector, "--scope", "user")
    else:
        host_cli.run("claude", "plugin", "install", selector, "--scope", "user")


def codex(action: Action, name: str, target: Path, marketplaces: tuple[str, ...]) -> None:
    entries = host_cli.marketplaces("codex")
    if action == "uninstall":
        for marketplace in marketplaces:
            _remove_codex_marketplace(entries, name, marketplace)
        return

    _remove_other_marketplaces("codex", entries, name, marketplaces[1:])
    primary = marketplaces[0]
    entry = entries.get(primary)
    if entry is not None and host_cli.marketplace_path(entry) != target.resolve():
        _remove_codex_marketplace(entries, name, primary)
        entry = None
    if entry is None:
        host_cli.run("codex", "plugin", "marketplace", "add", str(target))
    host_cli.run("codex", "plugin", "add", f"{name}@{primary}")


def _claude_plugin_is_installed(selector: str) -> bool:
    result = host_cli.run("claude", "plugin", "list", capture_output=True)
    return selector in result.stdout


def _remove_other_marketplaces(
    host: Literal["claude", "codex"],
    entries: dict[str, MarketplaceEntry],
    name: str,
    marketplaces: tuple[str, ...],
) -> None:
    for marketplace in marketplaces:
        if host == "claude":
            _remove_claude_marketplace(entries, name, marketplace)
        else:
            _remove_codex_marketplace(entries, name, marketplace)


def _remove_claude_marketplace(
    entries: dict[str, MarketplaceEntry], name: str, marketplace: str
) -> None:
    if marketplace not in entries:
        return
    host_cli.run(
        "claude",
        "plugin",
        "uninstall",
        "--scope",
        "user",
        f"{name}@{marketplace}",
        "--keep-data",
        check=False,
    )
    host_cli.run("claude", "plugin", "marketplace", "remove", marketplace)


def _remove_codex_marketplace(
    entries: dict[str, MarketplaceEntry], name: str, marketplace: str
) -> None:
    if marketplace not in entries:
        return
    host_cli.run("codex", "plugin", "remove", f"{name}@{marketplace}", check=False)
    host_cli.run("codex", "plugin", "marketplace", "remove", marketplace)
