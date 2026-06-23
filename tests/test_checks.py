import subprocess
from pathlib import Path

from docgraph.checks import list_issues
from docgraph.config import Config
from docgraph.indexer import build_index


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "x"],
        cwd=tmp_path, check=True, capture_output=True,
    )
    return tmp_path


def test_dangling_reported(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    issues = list_issues(idx, types=["dangling"])
    assert any(i.type == "dangling" for i in issues)


def test_deterministic_order(tmp_path: Path):
    repo = _repo(
        tmp_path,
        {"docs/a.md": "# A\n\n[x](no1.md)\n", "docs/b.md": "# B\n\n[y](no2.md)\n"},
    )
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    a = [(i.type, i.path) for i in list_issues(idx)]
    b = [(i.type, i.path) for i in list_issues(idx)]
    assert a == sorted(a) and a == b


def test_contradiction_detected(tmp_path: Path):
    repo = _repo(
        tmp_path,
        {"docs/archive/old.md": "# Old\n\n## Agent Index\n- **Kind:** spec\n- **Status:** active\n"},
    )
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    assert any(i.type == "contradiction" for i in list_issues(idx, types=["contradiction"]))


def test_schema_skew_emits_issue(tmp_path: Path):
    from docgraph.config import load_config

    (tmp_path / "docgraph.toml").write_text('schema_version = 999\nroots = ["docs"]\n')
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    idx = build_index(repo, load_config(repo), tmp_path / "idx.db")
    assert any(i.type == "schema_skew" for i in list_issues(idx, types=["schema_skew"]))
