"""Guards the layered package layout: import direction and stale patch targets.

``LAYERS`` names each subpackage and its layer. A module may import its own layer and lower
layers, every import counted, lazy ones included. Modules still flat at the package root are
skipped as sources and as targets until the task that moves them.
"""

from __future__ import annotations

import ast
import importlib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator
    from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT / "src" / "agent_practice_docs"
PACKAGE = "agent_practice_docs"

LAYERS: dict[str, int] = {
    "core": 1,
    "semantic": 2,
    "index": 3,
    "retrieval": 4,
    "memory": 5,
    "workflows": 6,
    "interfaces": 7,
}
CORE_VERSION = f"{PACKAGE}.core.version"
PROMOTION = f"{PACKAGE}.workflows.promotion"
CLI = f"{PACKAGE}.interfaces.cli"


# --- import collection ---------------------------------------------------------------------


@dataclass(frozen=True)
class _Import:
    file: Path
    lineno: int
    target: str


def _module_parts(source_dir: Path, path: Path) -> list[str]:
    parts = [PACKAGE, *path.relative_to(source_dir).with_suffix("").parts]
    if parts[-1] == "__init__":
        parts.pop()
    return parts


def _imports(source_dir: Path, path: Path) -> Iterator[_Import]:
    """Yield every absolute dotted import target in ``path``, lazy imports included."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    parts = _module_parts(source_dir, path)
    package = parts if path.name == "__init__.py" else parts[:-1]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield _Import(path, node.lineno, alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[: len(package) - (node.level - 1)]
                module = ".".join([*base, *([node.module] if node.module else [])])
            else:
                module = node.module or ""
            for alias in node.names:
                yield _Import(path, node.lineno, f"{module}.{alias.name}")


def _classify(target: str) -> str | None:
    """Return the subpackage a target lives in, or None for outside, root and flat targets."""
    parts = target.split(".")
    if parts[0] != PACKAGE or len(parts) < 2:
        return None
    head = parts[1]
    if head in LAYERS or head == "writing":
        return head
    return None


def _owner(source_dir: Path, path: Path) -> str | None:
    head = path.relative_to(source_dir).parts[0]
    return head if head in LAYERS or head == "writing" else None


def _is_under(target: str, prefix: str) -> bool:
    return target == prefix or target.startswith(prefix + ".")


def _layer_violations(source_dir: Path) -> list[str]:
    found: list[str] = []
    for path in sorted(source_dir.rglob("*.py")):
        owner = _owner(source_dir, path)
        if owner is None or owner == "writing":
            continue
        own_parts = _module_parts(source_dir, path)
        own_module = ".".join(own_parts)
        for imp in _imports(source_dir, path):
            where = f"{path.relative_to(source_dir)}:{imp.lineno} imports {imp.target}"
            target_pkg = _classify(imp.target)
            if target_pkg in LAYERS and LAYERS[target_pkg] > LAYERS[owner]:
                found.append(f"{where} (layer {LAYERS[owner]} imports layer {LAYERS[target_pkg]})")
            if (
                owner == "workflows"
                and _is_under(imp.target, PROMOTION)
                and not _is_under(own_module, PROMOTION)
            ):
                found.append(f"{where} (workflows outside promotion import promotion)")
            if _is_under(own_module, f"{PACKAGE}.interfaces.mcp") and _is_under(imp.target, CLI):
                found.append(f"{where} (mcp imports cli)")
    return found


def _writing_violations(source_dir: Path) -> list[str]:
    found: list[str] = []
    for path in sorted((source_dir / "writing").rglob("*.py")):
        for imp in _imports(source_dir, path):
            target_pkg = _classify(imp.target)
            if target_pkg in LAYERS and target_pkg != "core":
                found.append(f"{path.relative_to(source_dir)}:{imp.lineno} imports {imp.target}")
    return found


def test_layers_import_downward() -> None:
    assert _layer_violations(SOURCE_DIR) == []


def test_writing_imports_only_core() -> None:
    assert _writing_violations(SOURCE_DIR) == []


@pytest.mark.xfail(strict=True, reason="Task 2 adds core.version and the root imports it")
def test_package_root_imports_only_version() -> None:
    targets = {
        imp.target.rsplit(".", 1)[0] if imp.target.startswith(PACKAGE) else imp.target
        for imp in _imports(SOURCE_DIR, SOURCE_DIR / "__init__.py")
        if imp.target.startswith(PACKAGE)
    }
    assert targets == {CORE_VERSION}


def _write(base: Path, rel: str, text: str) -> None:
    path = base / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_layer_rules_flag_planted_violations(tmp_path: Path) -> None:
    _write(tmp_path, "__init__.py", "")
    _write(
        tmp_path, "core/a.py", "def f() -> None:\n    from agent_practice_docs.semantic import b\n"
    )
    _write(tmp_path, "semantic/b.py", "from agent_practice_docs.core import a\n")
    _write(tmp_path, "workflows/c.py", "from .promotion import service\n")
    _write(tmp_path, "workflows/promotion/service.py", "from agent_practice_docs.core import a\n")
    _write(tmp_path, "interfaces/mcp/m.py", "from agent_practice_docs.interfaces import cli\n")
    _write(
        tmp_path,
        "writing/w.py",
        "import agent_practice_docs.index.x\nfrom agent_practice_docs.core import a\n",
    )
    _write(tmp_path, "flat.py", "")
    layer = _layer_violations(tmp_path)
    assert len(layer) == 3
    assert any(v.startswith("core/a.py:2") for v in layer)
    assert any("workflows outside promotion" in v for v in layer)
    assert any("mcp imports cli" in v for v in layer)
    assert len(_writing_violations(tmp_path)) == 1


# --- stale patch targets -------------------------------------------------------------------


def _load(path: str) -> ModuleType | None:
    try:
        return importlib.import_module(path)
    except ImportError:
        return None


def _is_module(path: str) -> bool:
    return path.startswith(PACKAGE) and _load(path) is not None


def _bound_modules(tree: ast.Module) -> dict[str, str]:
    """Map local names bound by this file's imports to the ``agent_practice_docs`` module."""
    bound: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if not alias.name.startswith(PACKAGE):
                    continue
                if alias.asname:
                    bound[alias.asname] = alias.name
                else:
                    bound[PACKAGE] = PACKAGE
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if not _is_module(node.module):
                continue
            for alias in node.names:
                if _is_module(f"{node.module}.{alias.name}"):
                    bound[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return bound


def _resolve(node: ast.expr, bound: dict[str, str]) -> str | None:
    """Return the module path an expression names, if it is a bound module or submodule."""
    if isinstance(node, ast.Name):
        return bound.get(node.id)
    if isinstance(node, ast.Attribute):
        base = _resolve(node.value, bound)
        if base is not None and _is_module(f"{base}.{node.attr}"):
            return f"{base}.{node.attr}"
    return None


def _dotted_miss(target: str) -> bool:
    """True when a dotted string target does not resolve to an existing attribute."""
    parts = target.split(".")
    for cut in range(len(parts), 0, -1):
        module = _load(".".join(parts[:cut]))
        if module is None:
            continue
        obj: object = module
        for name in parts[cut:]:
            if not hasattr(obj, name):
                return True
            obj = getattr(obj, name)
        return False
    return True


def _string(node: ast.expr) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _keyword_false(call: ast.Call, name: str) -> bool:
    return any(
        kw.arg == name and isinstance(kw.value, ast.Constant) and kw.value.value is False
        for kw in call.keywords
    )


def _keyword_true(call: ast.Call, name: str) -> bool:
    return any(
        kw.arg == name and isinstance(kw.value, ast.Constant) and kw.value.value is True
        for kw in call.keywords
    )


def _is_monkeypatch(node: ast.expr) -> bool:
    return isinstance(node, ast.Name) and ("monkeypatch" in node.id or node.id == "mp")


def _is_patch(node: ast.expr) -> bool:
    return (isinstance(node, ast.Name) and node.id == "patch") or (
        isinstance(node, ast.Attribute) and node.attr == "patch"
    )


def _call_misses(call: ast.Call, bound: dict[str, str]) -> list[str]:
    """Return a description of each stale target in one call; empty when none."""
    func = call.func
    if not isinstance(func, ast.Attribute) or not call.args:
        return []
    first = call.args[0]
    is_setattr = _is_monkeypatch(func.value) and func.attr in {"setattr", "delattr"}
    is_patch_object = func.attr == "object" and _is_patch(func.value)
    is_patch = _is_patch(func) and not is_patch_object
    if is_setattr and _keyword_false(call, "raising"):
        return []
    if is_patch_object and _keyword_true(call, "create"):
        return []
    if (is_setattr or is_patch) and (dotted := _string(first)) is not None:
        if not dotted.startswith(PACKAGE) or (is_patch and _keyword_true(call, "create")):
            return []
        return [dotted] if _dotted_miss(dotted) else []
    if (is_setattr or is_patch_object) and len(call.args) >= 2:
        name = _string(call.args[1])
        module = _resolve(first, bound)
        if name is not None and module is not None:
            loaded = _load(module)
            if loaded is not None and not hasattr(loaded, name):
                return [f"{module}.{name}"]
    return []


def _stale_references(path: Path, root: Path = ROOT) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError:
        return []
    bound = _bound_modules(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            found.extend(
                f"{path.relative_to(root)}:{node.lineno} {miss}"
                for miss in _call_misses(node, bound)
            )
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            module = _resolve(node.value, bound)
            if module is None or _resolve(node, bound) is not None:
                continue
            loaded = _load(module)
            if loaded is not None and not hasattr(loaded, node.attr):
                found.append(f"{path.relative_to(root)}:{node.lineno} {module}.{node.attr}")
    return found


def _scanned_files() -> list[Path]:
    return sorted([*(ROOT / "tests").rglob("*.py"), *(ROOT / "scripts").rglob("*.py")])


def test_no_stale_module_references() -> None:
    misses = [miss for path in _scanned_files() for miss in _stale_references(path)]
    assert misses == [], "stale references:\n" + "\n".join(misses)


def test_stale_scan_flags_planted_references(tmp_path: Path) -> None:
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import agent_practice_docs.embed as m\n"
        "def t(monkeypatch):\n"
        "    monkeypatch.setattr('agent_practice_docs.embed.nope_a', 1)\n"
        "    monkeypatch.setattr(m, 'nope_b', 1)\n"
        "    monkeypatch.setattr(m, 'new_ok', 1, raising=False)\n"
        "    return m.nope_c\n",
        encoding="utf-8",
    )
    misses = _stale_references(sample, tmp_path)
    assert [m.rsplit(" ", 1)[1] for m in misses] == [
        "agent_practice_docs.embed.nope_a",
        "agent_practice_docs.embed.nope_b",
        "agent_practice_docs.embed.nope_c",
    ]
