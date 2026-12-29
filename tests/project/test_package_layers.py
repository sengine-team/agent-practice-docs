"""Guards the layered package layout: import direction and stale patch targets.

``LAYERS`` names each subpackage and its layer. A module may import its own layer and lower
layers, every import counted, lazy ones included. Modules still flat at the package root are
skipped as sources and as targets until the task that moves them. A name counts as a
subpackage only when its directory holds an ``__init__.py``.

The stale-reference scan reads ``monkeypatch.setattr``/``delattr`` on any receiver, ``patch``,
``patch.object``, ``patch.multiple`` and ``patch.dict`` (as call, decorator or ``with``), and
attribute reads on imported ``agent_practice_docs`` modules. Limits: ``importlib`` and
``__import__`` strings are not checked, and a patch on a name that still exists but is no longer
read by the code under test cannot be detected statically.
"""

from __future__ import annotations

import ast
import importlib
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator
    from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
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
MEMORY = f"{PACKAGE}.memory"
CLI = f"{PACKAGE}.interfaces.cli"
# ``semantic`` splits into two sides over a shared base (settings, provider, daemon_files).
# ``embedding`` may import ``daemon_client``, never the reverse; the base imports neither.
# ``semantic.daemon`` and ``semantic.control`` are the public entry modules of each side.
SEMANTIC = f"{PACKAGE}.semantic"
DAEMON_CLIENT_SIDE = (f"{SEMANTIC}.daemon_client", f"{SEMANTIC}.control")
EMBEDDING_SIDE = (f"{SEMANTIC}.embedding", f"{SEMANTIC}.daemon")
# ``index`` and ``memory`` each split in two. The indexer side of ``index`` builds on
# ``index.store``, which never imports it back. ``memory.search`` builds on the memory base
# (config, identity, sources, state), which never imports it back.
INDEX = f"{PACKAGE}.index"
INDEX_STORE = f"{INDEX}.store"
MEMORY_SEARCH = f"{MEMORY}.search"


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
            module = _from_module(node, package)
            for alias in node.names:
                yield _Import(path, node.lineno, f"{module}.{alias.name}")


def _from_module(node: ast.ImportFrom, package: list[str]) -> str:
    if not node.level:
        return node.module or ""
    base = package[: len(package) - (node.level - 1)]
    return ".".join([*base, *([node.module] if node.module else [])])


def _is_subpackage(source_dir: Path, name: str) -> bool:
    return (name in LAYERS or name == "writing") and (source_dir / name / "__init__.py").is_file()


def _classify(source_dir: Path, target: str) -> str | None:
    """Return the subpackage a target lives in, or None for outside, root and flat targets."""
    parts = target.split(".")
    if parts[0] != PACKAGE or len(parts) < 2:
        return None
    return parts[1] if _is_subpackage(source_dir, parts[1]) else None


def _owner(source_dir: Path, path: Path) -> str | None:
    head = path.relative_to(source_dir).parts[0]
    return head if _is_subpackage(source_dir, head) else None


def _is_under(target: str, prefix: str) -> bool:
    return target == prefix or target.startswith(prefix + ".")


def _layer_violations(source_dir: Path) -> list[str]:
    found: list[str] = []
    for path in sorted(source_dir.rglob("*.py")):
        owner = _owner(source_dir, path)
        if owner is None or owner == "writing":
            continue
        own_module = ".".join(_module_parts(source_dir, path))
        for imp in _imports(source_dir, path):
            where = f"{path.relative_to(source_dir).as_posix()}:{imp.lineno} imports {imp.target}"
            reasons = (
                _upward_violation(source_dir, owner, imp.target),
                _workflows_violation(own_module, imp.target),
                _interface_violation(own_module, imp.target),
                _semantic_side_violation(own_module, imp.target),
                _split_half_violation(own_module, imp.target),
            )
            found.extend(f"{where} ({reason})" for reason in reasons if reason is not None)
    return found


def _upward_violation(source_dir: Path, owner: str, target: str) -> str | None:
    target_pkg = _classify(source_dir, target)
    if target_pkg in LAYERS and LAYERS[target_pkg] > LAYERS[owner]:
        return f"layer {LAYERS[owner]} imports layer {LAYERS[target_pkg]}"
    return None


def _workflows_violation(own_module: str, target: str) -> str | None:
    """Only ``workflows.promotion`` may import promotion or memory."""
    if not _is_under(own_module, f"{PACKAGE}.workflows") or _is_under(own_module, PROMOTION):
        return None
    if _is_under(target, PROMOTION):
        return "workflows outside promotion import promotion"
    if _is_under(target, MEMORY):
        return "workflows outside promotion import memory"
    return None


def _interface_violation(own_module: str, target: str) -> str | None:
    if _is_under(own_module, f"{PACKAGE}.interfaces.mcp") and _is_under(target, CLI):
        return "mcp imports cli"
    return None


def _split_half_violation(own_module: str, target: str) -> str | None:
    """Name the broken rule when the lower half of ``index`` or ``memory`` imports the upper."""
    if (
        _is_under(own_module, INDEX_STORE)
        and _is_under(target, INDEX)
        and not _is_under(target, INDEX_STORE)
    ):
        return "index store imports the indexer side"
    if (
        _is_under(own_module, MEMORY)
        and not _is_under(own_module, MEMORY_SEARCH)
        and _is_under(target, MEMORY_SEARCH)
    ):
        return "memory base imports memory search"
    return None


def _on_side(module: str, side: tuple[str, ...]) -> bool:
    return any(_is_under(module, prefix) for prefix in side)


def _semantic_side_violation(own_module: str, target: str) -> str | None:
    """Name the broken rule when a ``semantic`` module imports across the client/daemon seam."""
    if not _is_under(own_module, SEMANTIC) or _on_side(own_module, EMBEDDING_SIDE):
        return None
    if _on_side(target, EMBEDDING_SIDE):
        if _on_side(own_module, DAEMON_CLIENT_SIDE):
            return "semantic daemon client imports embedding"
        return "semantic base imports embedding"
    if _on_side(target, DAEMON_CLIENT_SIDE) and not _on_side(own_module, DAEMON_CLIENT_SIDE):
        return "semantic base imports daemon client"
    return None


def _writing_violations(source_dir: Path) -> list[str]:
    found: list[str] = []
    for path in sorted((source_dir / "writing").rglob("*.py")):
        for imp in _imports(source_dir, path):
            target_pkg = _classify(source_dir, imp.target)
            if target_pkg in LAYERS and target_pkg != "core":
                found.append(
                    f"{path.relative_to(source_dir).as_posix()}:{imp.lineno} imports {imp.target}"
                )
    return found


# Inside writing, a part may import its own rank and lower ranks. The root modules, such as
# standard, rank with scan. scan imports nothing else of the package except core.type_defs,
# because scripts/sync_writing_fallback.py copies it into the standalone writing-docs plugin.
WRITING = f"{PACKAGE}.writing"
WRITING_RANKS: dict[str, int] = {"root": 1, "scan": 1, "check": 2, "edit": 3}
PORTABLE_CORE = f"{PACKAGE}.core.type_defs"


def _writing_part(target: str) -> str | None:
    """Return the part of writing a dotted target lives in, or None outside writing."""
    if not _is_under(target, WRITING):
        return None
    parts = target.split(".")
    return parts[2] if len(parts) > 3 and parts[2] in WRITING_RANKS else "root"


def _writing_seam_violations(source_dir: Path) -> list[str]:
    found: list[str] = []
    for path in sorted((source_dir / "writing").rglob("*.py")):
        own = _writing_part(".".join(_module_parts(source_dir, path)))
        if own is None:
            continue
        for imp in _imports(source_dir, path):
            where = f"{path.relative_to(source_dir).as_posix()}:{imp.lineno} imports {imp.target}"
            target = _writing_part(imp.target)
            if target is not None and WRITING_RANKS[target] > WRITING_RANKS[own]:
                found.append(f"{where} (writing.{own} imports writing.{target})")
            portable = target == "scan" or _is_under(imp.target, PORTABLE_CORE)
            if own == "scan" and imp.target.startswith(f"{PACKAGE}.") and not portable:
                found.append(f"{where} (writing.scan must stay portable)")
    return found


def test_writing_parts_import_downward() -> None:
    assert _writing_seam_violations(SOURCE_DIR) == []


def test_writing_seam_rules_flag_planted_violations(tmp_path: Path) -> None:
    _write(tmp_path, "__init__.py", "")
    _write(tmp_path, "writing/standard.py", "")
    for part in WRITING_RANKS.keys() - {"root"}:
        (tmp_path / "writing" / part).mkdir()
        (tmp_path / "writing" / part / "__init__.py").touch()
    (tmp_path / "writing" / "scan" / "rules.py").write_text(
        "from agent_practice_docs.writing.check import report\n"
        "from agent_practice_docs.writing import standard\n"
        "from agent_practice_docs.core.type_defs import is_object\n",
        encoding="utf-8",
    )
    (tmp_path / "writing" / "check" / "report.py").write_text(
        "from agent_practice_docs.writing.edit import session\n"
        "from agent_practice_docs.writing.scan import rules\n",
        encoding="utf-8",
    )
    found = _writing_seam_violations(tmp_path)
    assert len(found) == 4
    assert sum("must stay portable" in v for v in found) == 2
    assert any("writing.scan imports writing.check" in v for v in found)
    assert any("writing.check imports writing.edit" in v for v in found)


def test_layers_import_downward() -> None:
    assert _layer_violations(SOURCE_DIR) == []


def test_writing_imports_only_core() -> None:
    assert _writing_violations(SOURCE_DIR) == []


def test_package_root_imports_only_version() -> None:
    assert _root_import_ok(SOURCE_DIR)


def _root_import_ok(source_dir: Path) -> bool:
    """True when the root imports ``core.version`` (or names from it) and no other package module."""
    targets = [
        imp.target
        for imp in _imports(source_dir, source_dir / "__init__.py")
        if imp.target.startswith(PACKAGE)
    ]
    return bool(targets) and all(_is_under(t, CORE_VERSION) for t in targets)


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("from agent_practice_docs.core.version import __version__\n", True),
        ("from agent_practice_docs.core import version\n", True),
        ("import agent_practice_docs.core.version\n", True),
        ("from .core.version import __version__\n", True),
        ("from agent_practice_docs.core import config\n", False),
        ("from agent_practice_docs.core.version import v\nfrom . import cli\n", False),
        ("from importlib.metadata import version\n", False),
    ],
)
def test_root_import_rule(tmp_path: Path, text: str, ok: bool) -> None:
    (tmp_path / "__init__.py").write_text(text, encoding="utf-8")
    assert _root_import_ok(tmp_path) is ok


def _write(base: Path, rel: str, text: str) -> None:
    path = base / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if "/" in rel:
        (base / rel.split("/", 1)[0] / "__init__.py").touch()
    path.write_text(text, encoding="utf-8")


def test_layer_rules_flag_planted_violations(tmp_path: Path) -> None:
    _write(tmp_path, "__init__.py", "")
    _write(
        tmp_path, "core/a.py", "def f() -> None:\n    from agent_practice_docs.semantic import b\n"
    )
    _write(tmp_path, "semantic/b.py", "from agent_practice_docs.core import a\n")
    _write(tmp_path, "workflows/c.py", "from .promotion import service\n")
    _write(
        tmp_path,
        "workflows/promotion/service.py",
        "from agent_practice_docs.core import a\nfrom agent_practice_docs.memory import store\n",
    )
    _write(tmp_path, "workflows/d.py", "import agent_practice_docs.memory.search.store\n")
    _write(tmp_path, "interfaces/mcp/m.py", "from agent_practice_docs.interfaces import cli\n")
    _write(
        tmp_path,
        "writing/w.py",
        "import agent_practice_docs.index.x\nfrom agent_practice_docs.core import a\n",
    )
    _write(tmp_path, "index/x.py", "")
    _write(tmp_path, "flat.py", "")
    _write(tmp_path, "memory.py", "")
    _write(tmp_path, "core/flat_user.py", "from agent_practice_docs import memory\n")
    _write(
        tmp_path,
        "semantic/daemon_client/c.py",
        "from agent_practice_docs.semantic.embedding import embed\n",
    )
    _write(tmp_path, "semantic/base.py", "from agent_practice_docs.semantic import control\n")
    _write(
        tmp_path,
        "semantic/embedding/e.py",
        "from agent_practice_docs.semantic.daemon_client import control\n",
    )
    layer = _layer_violations(tmp_path)
    assert len(layer) == 6
    assert any("semantic daemon client imports embedding" in v for v in layer)
    assert any("semantic base imports daemon client" in v for v in layer)
    assert any(v.startswith("core/a.py:2") for v in layer)
    assert any("workflows outside promotion import promotion" in v for v in layer)
    assert any(
        v.startswith("workflows/d.py:1") and "workflows outside promotion import memory" in v
        for v in layer
    )
    assert any("mcp imports cli" in v for v in layer)
    assert len(_writing_violations(tmp_path)) == 1


def test_split_half_rules_flag_planted_violations(tmp_path: Path) -> None:
    _write(tmp_path, "__init__.py", "")
    _write(tmp_path, "index/store/s.py", "from agent_practice_docs.index import indexer\n")
    _write(tmp_path, "index/indexer.py", "from agent_practice_docs.index.store import s\n")
    _write(tmp_path, "memory/config.py", "from agent_practice_docs.memory.search import r\n")
    _write(tmp_path, "memory/search/r.py", "from agent_practice_docs.memory import config\n")
    layer = _layer_violations(tmp_path)
    assert len(layer) == 2
    assert any(
        v.startswith("index/store/s.py:1") and "index store imports the indexer side" in v
        for v in layer
    )
    assert any(
        v.startswith("memory/config.py:1") and "memory base imports memory search" in v
        for v in layer
    )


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
            bound.update(_import_bindings(node))
        elif isinstance(node, ast.ImportFrom):
            bound.update(_from_bindings(node))
    return bound


def _import_bindings(node: ast.Import) -> Iterator[tuple[str, str]]:
    for alias in node.names:
        if alias.name.startswith(PACKAGE):
            yield (alias.asname, alias.name) if alias.asname else (PACKAGE, PACKAGE)


def _from_bindings(node: ast.ImportFrom) -> Iterator[tuple[str, str]]:
    if node.level or not node.module or not _is_module(node.module):
        return
    for alias in node.names:
        if _is_module(f"{node.module}.{alias.name}"):
            yield alias.asname or alias.name, f"{node.module}.{alias.name}"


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


_PATCH_OPTIONS = {"spec", "create", "spec_set", "autospec", "new_callable"}


def _is_patch(node: ast.expr) -> bool:
    return (isinstance(node, ast.Name) and node.id == "patch") or (
        isinstance(node, ast.Attribute) and node.attr == "patch"
    )


def _dotted_target(dotted: str, *, new_ok: bool) -> list[str]:
    """Check a dotted string target; with ``new_ok`` only the parent path must exist."""
    if not dotted.startswith(PACKAGE):
        return []
    if new_ok:
        parent = dotted.rsplit(".", 1)[0]
        return [dotted] if parent != dotted and _dotted_miss(parent) else []
    return [dotted] if _dotted_miss(dotted) else []


def _attr_target(obj: ast.expr, name: str, bound: dict[str, str], *, new_ok: bool) -> list[str]:
    module = _resolve(obj, bound)
    if module is None or new_ok:
        return []
    loaded = _load(module)
    return [f"{module}.{name}"] if loaded is not None and not hasattr(loaded, name) else []


def _call_misses(call: ast.Call, bound: dict[str, str]) -> list[str]:
    """Return a description of each stale target in one call; empty when none."""
    func = call.func
    if not call.args and not call.keywords:
        return []
    new_ok = _keyword_false(call, "raising") or _keyword_true(call, "create")
    # monkeypatch.setattr / delattr on any receiver (``monkeypatch.context()`` bindings too).
    if isinstance(func, ast.Attribute) and func.attr in {"setattr", "delattr"} and call.args:
        return _setattr_misses(call, bound, new_ok=new_ok)
    # patch("a.b.name")
    if _is_patch(func):
        dotted = _first_string(call)
        return _dotted_target(dotted, new_ok=new_ok) if dotted is not None else []
    if isinstance(func, ast.Attribute) and _is_patch(func.value) and call.args:
        return _patch_method_misses(func.attr, call, bound, new_ok=new_ok)
    return []


def _first_string(call: ast.Call) -> str | None:
    return _string(call.args[0]) if call.args else None


def _setattr_misses(call: ast.Call, bound: dict[str, str], *, new_ok: bool) -> list[str]:
    dotted = _first_string(call)
    if dotted is not None:
        return _dotted_target(dotted, new_ok=new_ok)
    second = _string(call.args[1]) if len(call.args) > 1 else None
    if second is None:
        return []
    return _attr_target(call.args[0], second, bound, new_ok=new_ok)


def _patch_method_misses(
    method: str, call: ast.Call, bound: dict[str, str], *, new_ok: bool
) -> list[str]:
    """Check ``patch.object``, ``patch.dict`` and ``patch.multiple``."""
    second = _string(call.args[1]) if len(call.args) > 1 else None
    dotted = _first_string(call)
    if method == "object" and second is not None:
        return _attr_target(call.args[0], second, bound, new_ok=new_ok)
    if method == "dict" and dotted is not None:
        return _dotted_target(dotted, new_ok=False)
    if method == "multiple":
        return _multiple_misses(call, bound, new_ok=new_ok)
    return []


def _multiple_misses(call: ast.Call, bound: dict[str, str], *, new_ok: bool) -> list[str]:
    names = [k.arg for k in call.keywords if k.arg and k.arg not in _PATCH_OPTIONS]
    dotted = _first_string(call)
    if dotted is None:
        return [m for n in names for m in _attr_target(call.args[0], n, bound, new_ok=new_ok)]
    if not dotted.startswith(PACKAGE) or new_ok:
        return []
    return [f"{dotted}.{n}" for n in names if _dotted_miss(f"{dotted}.{n}")]


def _stale_references(path: Path, root: Path = ROOT) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError:
        return []
    bound = _bound_modules(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            misses = _call_misses(node, bound)
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            misses = _attribute_misses(node, bound)
        else:
            continue
        found.extend(f"{path.relative_to(root)}:{node.lineno} {miss}" for miss in misses)
    return found


def _attribute_misses(node: ast.Attribute, bound: dict[str, str]) -> list[str]:
    module = _resolve(node.value, bound)
    if module is None or _resolve(node, bound) is not None:
        return []
    loaded = _load(module)
    if loaded is None or hasattr(loaded, node.attr):
        return []
    return [f"{module}.{node.attr}"]


def _scanned_files() -> list[Path]:
    return sorted([*(ROOT / "tests").rglob("*.py"), *(ROOT / "scripts").rglob("*.py")])


def test_no_stale_module_references() -> None:
    misses = [miss for path in _scanned_files() for miss in _stale_references(path)]
    assert misses == [], "stale references:\n" + "\n".join(misses)


def test_stale_scan_flags_planted_references(tmp_path: Path) -> None:
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import agent_practice_docs.core.slug as m\n"
        "def t(monkeypatch):\n"
        "    monkeypatch.setattr('agent_practice_docs.core.slug.nope_a', 1)\n"
        "    monkeypatch.setattr(m, 'nope_b', 1)\n"
        "    monkeypatch.setattr(m, 'new_ok', 1, raising=False)\n"
        "    monkeypatch.setattr('agent_practice_docs.core.slug.new_ok', 1, raising=False)\n"
        "    monkeypatch.setattr('agent_practice_docs.gone.new_ok', 1, raising=False)\n"
        "    with monkeypatch.context() as ctx:\n"
        "        ctx.setattr(m, 'nope_d', 1)\n"
        "    with patch('agent_practice_docs.core.slug.nope_e'):\n"
        "        pass\n"
        "    with mock.patch.object(m, 'nope_f'):\n"
        "        pass\n"
        "    with patch.object(m, 'github_slug'):\n"
        "        pass\n"
        "    with patch.multiple('agent_practice_docs.core.slug', nope_g=1, github_slug=2):\n"
        "        pass\n"
        "    with patch.dict('agent_practice_docs.core.slug.nope_h', {}):\n"
        "        pass\n"
        "    return m.nope_c\n"
        "@patch('agent_practice_docs.core.slug.nope_i')\n"
        "def deco(x): ...\n",
        encoding="utf-8",
    )
    misses = _stale_references(sample, tmp_path)
    assert sorted(m.rsplit(" ", 1)[1] for m in misses) == sorted(
        [
            "agent_practice_docs.core.slug.nope_a",
            "agent_practice_docs.core.slug.nope_b",
            "agent_practice_docs.gone.new_ok",
            "agent_practice_docs.core.slug.nope_d",
            "agent_practice_docs.core.slug.nope_e",
            "agent_practice_docs.core.slug.nope_f",
            "agent_practice_docs.core.slug.nope_g",
            "agent_practice_docs.core.slug.nope_h",
            "agent_practice_docs.core.slug.nope_c",
            "agent_practice_docs.core.slug.nope_i",
        ]
    )


def test_workflows_modules_live_in_chartered_subpackages() -> None:
    """Require charters for workflow code and allow explicitly listed package markers."""
    config = tomllib.loads((ROOT / "agent-practice-sprawl.toml").read_text(encoding="utf-8"))
    patterns = [
        pattern
        for module in config["module"]
        if module["name"].startswith("workflows")
        for pattern in module["paths"]
    ]
    unassigned_paths = next(
        module["paths"] for module in config["module"] if module["name"] == "unassigned"
    )
    workflows_dir = SOURCE_DIR / "workflows"
    flat = [path.name for path in workflows_dir.glob("*.py") if path.name != "__init__.py"]
    assert flat == []
    nested = [
        PurePosixPath(path.relative_to(ROOT).as_posix())
        for path in sorted(workflows_dir.rglob("*.py"))
        if path.parent != workflows_dir
    ]
    assert nested
    for rel in nested:
        if any(rel.full_match(pattern) for pattern in patterns):
            continue
        assert rel.name == "__init__.py", rel
        assert rel.as_posix() in unassigned_paths, rel
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        assert not tree.body or (len(tree.body) == 1 and ast.get_docstring(tree) is not None), rel


# Flat modules allowed at the package root beside ``__init__.py``. Each is a compatibility shim
# with a removal release; the layering rule does not apply to them.
ROOT_SHIMS: dict[str, str] = {
    # A console script generated by 0.14.1 imports ``agent_practice_docs.cli:app``. Remove in 0.16.0.
    "cli.py": CLI,
}


def test_package_root_holds_only_listed_shims() -> None:
    flat = sorted(path.name for path in SOURCE_DIR.glob("*.py") if path.name != "__init__.py")
    assert flat == sorted(ROOT_SHIMS)


@pytest.mark.parametrize(("name", "target"), sorted(ROOT_SHIMS.items()))
def test_root_shim_only_re_exports_its_target(name: str, target: str) -> None:
    targets = {
        imp.target
        for imp in _imports(SOURCE_DIR, SOURCE_DIR / name)
        if imp.target.startswith(PACKAGE)
    }
    assert targets
    assert all(_is_under(t, target) for t in targets)


def test_stale_console_script_still_finds_the_app() -> None:
    """0.14.1's generated script runs ``from agent_practice_docs.cli import app``."""
    legacy = importlib.import_module(f"{PACKAGE}.cli")
    current = importlib.import_module(CLI)
    assert legacy.app is current.app
