"""Run host plugin CLIs and read the JSON they print."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Literal, TypedDict, cast

if TYPE_CHECKING:
    from typing import TypeGuard


Host = Literal["agy", "claude", "codex", "grok"]


Action = Literal["install", "uninstall"]


class MarketplaceEntry(TypedDict, total=False):
    name: str
    path: str
    root: str
    installLocation: str


class McpServer(TypedDict, total=False):
    command: str
    args: list[str]
    env: dict[str, str]


def marketplaces(host: Literal["claude", "codex"]) -> dict[str, MarketplaceEntry]:
    result = run(host, "plugin", "marketplace", "list", "--json", capture_output=True)
    data = load_json(result.stdout, f"{host} marketplace list")
    raw_entries = data.get("marketplaces", []) if is_object(data) else data
    if not is_list(raw_entries):
        raise RuntimeError(f"{host} marketplace list did not return a list")
    entries: dict[str, MarketplaceEntry] = {}
    for raw_entry in raw_entries:
        if not is_object(raw_entry):
            continue
        raw_name = raw_entry.get("name")
        if not isinstance(raw_name, str):
            continue
        entry: MarketplaceEntry = {"name": raw_name}
        for key in ("path", "root", "installLocation"):
            value = raw_entry.get(key)
            if isinstance(value, str):
                entry[key] = value
        entries[raw_name] = entry
    return entries


def marketplace_path(entry: MarketplaceEntry) -> Path | None:
    for key in ("path", "root", "installLocation"):
        value = entry.get(key)
        if value is not None:
            return Path(value).resolve()
    return None


def plugin_count(host: str, name: str) -> int:
    result = run(host, "plugin", "list", "--json", capture_output=True)
    data = load_json(result.stdout, f"{host} plugin list")
    if not is_list(data):
        raise RuntimeError(f"{host} plugin list did not return a list")
    return sum(is_object(entry) and entry.get("name") == name for entry in data)


def load_json(raw: str, label: str) -> object:
    try:
        decoded: object = json.loads(raw)
        return decoded
    except json.JSONDecodeError as error:
        raise RuntimeError(f"{label} did not return valid JSON: {error}") from error


def is_object(value: object) -> TypeGuard[dict[str, object]]:
    if not isinstance(value, dict):
        return False
    # json.loads exposes untyped dictionaries. This boundary checks every key before
    # callers handle the mapping as a JSON object.
    pairs = cast("dict[object, object]", value)
    return all(isinstance(key, str) for key in pairs)


def is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def is_string_list(value: object) -> TypeGuard[list[str]]:
    return is_list(value) and all(isinstance(item, str) for item in value)


def is_string_dict(value: object) -> TypeGuard[dict[str, str]]:
    return is_object(value) and all(isinstance(item, str) for item in value.values())


def run(
    *command: str, capture_output: bool = False, check: bool = True
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=check, capture_output=capture_output, text=True)
