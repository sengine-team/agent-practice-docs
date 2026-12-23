"""What the sdist leaves out, and the dev gates pyproject and pre-commit define."""

from __future__ import annotations

import re
import subprocess
import tarfile
import tomllib
import zipfile
from typing import TYPE_CHECKING

from tests.project.install_support import PROJECT_VERSION, ROOT

if TYPE_CHECKING:
    from pathlib import Path


def test_sdist_excludes_dev_and_build_artifacts(tmp_path: Path) -> None:
    out_dir = tmp_path / "dist"
    subprocess.run(
        ["uv", "build", "--sdist", "--out-dir", str(out_dir)],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )

    archives = sorted(out_dir.glob("*.tar.gz"))
    assert [archive.name for archive in archives] == [
        f"agent_practice_docs-{PROJECT_VERSION}.tar.gz"
    ]
    template_sources = {
        "research": "docs/research/TEMPLATE.md",
        "spec": "docs/specs/TEMPLATE.md",
        "plan": "docs/plans/TEMPLATE.md",
        "runbook": "docs/runbooks/TEMPLATE.md",
        "decision": "docs/decisions/TEMPLATE.md",
        "issue": "docs/issues/TEMPLATE.md",
        "feature": "docs/features/TEMPLATE.md",
    }
    with tarfile.open(archives[0]) as archive:
        names = archive.getnames()
        for kind, source_path in template_sources.items():
            member = next(name for name in names if name.endswith(source_path))
            extracted = archive.extractfile(member)
            assert extracted is not None
            assert extracted.read() == (ROOT / source_path).read_bytes(), kind

    assert any(name.endswith("/src/agent_practice_docs/__init__.py") for name in names)
    assert any(name.endswith("/skills/using-agent-practice-docs/SKILL.md") for name in names)
    assert any(name.endswith("/skills/context-curator/SKILL.md") for name in names)
    assert any(name.endswith("/skills/doc-migrator/SKILL.md") for name in names)
    assert any(name.endswith("/skills/doc-migrator/agents/openai.yaml") for name in names)
    default_templates = tuple(f"/{path}" for path in template_sources.values())
    assert all(any(name.endswith(template) for name in names) for template in default_templates)
    forbidden = (
        "/.github/",
        "/.superpowers/",
        "/dist/",
        "/scripts/",
        "/tests/",
        "/justfile",
        "/install.sh",
        "/uv.lock",
    )
    assert not any(any(part in f"/{name}" for part in forbidden) for name in names)
    assert not any(
        "/docs/" in name and not any(name.endswith(template) for template in default_templates)
        for name in names
    )

    unpacked = tmp_path / "unpacked"
    with tarfile.open(archives[0]) as archive:
        archive.extractall(unpacked, filter="data")
    source_root = next(unpacked.iterdir())
    wheel_dir = tmp_path / "wheel"
    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(wheel_dir), str(source_root)],
        check=True,
        capture_output=True,
        text=True,
    )
    wheel = next(wheel_dir.glob("*.whl"))
    with zipfile.ZipFile(wheel) as archive:
        wheel_names = archive.namelist()
        for kind, source_path in template_sources.items():
            package_path = f"agent_practice_docs/templates/{kind}.md"
            assert package_path in wheel_names
            assert archive.read(package_path) == (ROOT / source_path).read_bytes()


def test_pyproject_and_precommit_define_dev_gates() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    groups = pyproject["dependency-groups"]
    lint_deps = "\n".join(groups["lint"])

    assert pyproject["tool"]["uv"]["required-version"] == ">=0.11.16"
    assert any(item["include-group"] == "lint" for item in groups["dev"])
    assert any(item["include-group"] == "test" for item in groups["dev"])
    assert "pre-commit" in lint_deps
    assert "gitlint" in lint_deps
    assert pyproject["tool"]["ruff"]["line-length"] == 100
    assert pyproject["tool"]["basedpyright"]["include"] == [
        "src",
        "tests",
        "scripts",
        "marketplace",
    ]
    assert "/tests" in pyproject["tool"]["hatch"]["build"]["targets"]["sdist"]["exclude"]
    assert "/skills" in pyproject["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]

    precommit = (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    for expected in (
        "default_install_hook_types: [pre-commit, commit-msg]",
        "pre-commit/pre-commit-hooks",
        "gitleaks/gitleaks",
        "astral-sh/ruff-pre-commit",
        "uv-lock-check",
        "basedpyright",
        "jorisroovers/gitlint",
    ):
        assert expected in precommit

    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "uv sync --locked --group all-dev --extra semantic" in workflow
    assert "extractions/setup-just@dd310ad5a97d8e7b41793f8ef055398d51ad4de6" in workflow
    assert "run: just format-check" in workflow
    assert "run: just ci-core" in workflow
    assert "run: just repo-ref-check" in workflow
    assert "run: just docs" in workflow
    assert "startsWith(github.ref, 'refs/tags/')" in workflow


def test_locked_ruff_matches_the_pre_commit_ruff() -> None:
    """``just ci`` skips the pre-commit ruff hooks, which is safe only at the same version."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = next(item["version"] for item in lock["package"] if item["name"] == "ruff")
    config = (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    pinned = re.search(r"ruff-pre-commit\n\s+rev: v(\S+)", config)

    assert pinned is not None
    assert pinned.group(1) == locked
