from pathlib import Path

from docgraph.config import SCHEMA_VERSION, load_config


def test_defaults_when_absent(tmp_path: Path):
    cfg = load_config(tmp_path)
    assert cfg.roots == ["docs"]
    assert cfg.mode == "git"
    assert cfg.freshness_days == 30
    assert "retired" in cfg.deprioritize


def test_reads_toml_and_detects_skew(tmp_path: Path):
    (tmp_path / "docgraph.toml").write_text(
        'schema_version = 999\nroots = ["d"]\nfreshness_days = 7\n'
    )
    cfg = load_config(tmp_path)
    assert cfg.roots == ["d"]
    assert cfg.freshness_days == 7
    assert cfg.schema_skew() is True
    assert SCHEMA_VERSION == 1
