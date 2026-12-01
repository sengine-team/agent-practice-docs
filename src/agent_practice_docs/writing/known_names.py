"""Module and package names that look like plan IDs but are not."""

from __future__ import annotations

import json
import re
import tomllib
from typing import TYPE_CHECKING

from agent_practice_docs.core.type_defs import is_list, is_object

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

# Import names with a digit, which the plan ID shape would otherwise match.
KNOWN_MODULES = frozenset(
    {
        "base64",
        "boto3",
        "bs4",
        "bz2",
        "cv2",
        "h5py",
        "html2text",
        "html5lib",
        "httplib2",
        "img2pdf",
        "jinja2",
        "lz4",
        "oauth2client",
        "onnx2torch",
        "pdf2image",
        "pg8000",
        "psycopg2",
        "py3exiv2",
        "py7zr",
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6",
        "s3fs",
        "tf2onnx",
        "web3",
    }
)
_REQUIREMENT_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")
_NODE_SECTIONS = (
    "dependencies",
    "devDependencies",
    "peerDependencies",
    "optionalDependencies",
)


def dependency_names(repo: Path) -> frozenset[str]:
    """Spellings of the packages that the repository's root manifests declare."""
    names = (
        *_python_names(_load(repo / "pyproject.toml", tomllib.loads)),
        *_node_names(_load(repo / "package.json", json.loads)),
    )
    spellings: set[str] = set()
    for name in names:
        lower = name.lower()
        spellings.update((name, lower, re.sub(r"[-.]+", "_", lower)))
    return frozenset(spellings)


def _load(path: Path, parse: Callable[[str], object]) -> dict[str, object]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        # A missing or unreadable manifest adds no names.
        return {}
    try:
        value = parse(text)
    except ValueError:
        # TOML and JSON decode errors are ValueErrors. A manifest that does not
        # parse adds no names, and the advisory scan goes on without them.
        return {}
    return value if is_object(value) else {}


def _python_groups(data: dict[str, object]) -> Iterator[object]:
    project = data.get("project")
    if is_object(project):
        yield project.get("dependencies")
        extras = project.get("optional-dependencies")
        if is_object(extras):
            yield from extras.values()
    groups = data.get("dependency-groups")
    if is_object(groups):
        yield from groups.values()


def _python_names(data: dict[str, object]) -> Iterator[str]:
    for group in _python_groups(data):
        if not is_list(group):
            continue
        for item in group:
            if isinstance(item, str) and (name := _REQUIREMENT_NAME.match(item.strip())):
                yield name.group()


def _node_names(data: dict[str, object]) -> Iterator[str]:
    for section in _NODE_SECTIONS:
        table = data.get(section)
        if is_object(table):
            # A scoped package such as @scope/name is imported by its full name;
            # only the last part can look like an ID.
            yield from (name.rsplit("/", 1)[-1] for name in table)
