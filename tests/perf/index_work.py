"""Deterministic cold, warm, and incremental work-count budget for index builds."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from collections import Counter
from contextlib import ExitStack
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

from agent_practice_docs.core import references
from agent_practice_docs.core.config import Config
from agent_practice_docs.index import loading
from agent_practice_docs.index.indexer import BuildOptions, build_index
from agent_practice_docs.workflows.documents.checks import list_issues

if TYPE_CHECKING:
    from agent_practice_docs.core.parse import ParsedDoc
    from agent_practice_docs.core.references import ReferenceMention

DEFAULT_DOC_COUNT = 250
DEFAULT_REF_COUNT = 25
_DML_PREFIXES = ("INSERT", "UPDATE", "DELETE", "REPLACE")


def _seed_workspace(root: Path, doc_count: int, ref_count: int) -> None:
    docs_dir = root / "docs"
    src_dir = root / "src"
    docs_dir.mkdir(parents=True, exist_ok=True)
    src_dir.mkdir(parents=True, exist_ok=True)
    for idx in range(doc_count):
        link = "" if idx == 0 else "\nSee [hub](doc-000.md).\n"
        body = (
            "---\n"
            "Status: active\n"
            "Owner: perf\n"
            "Kind: guide\n"
            "Level: I2\n"
            "Last verified: 2027-01-01\n"
            "---\n\n"
            f"# Guide {idx:03d}\n\n"
            f"Seeded body for perf-doc-{idx:03d}.{link}"
        )
        (docs_dir / f"doc-{idx:03d}.md").write_text(body, encoding="utf-8")
    for idx in range(ref_count):
        target = f"docs/doc-{idx % doc_count:03d}.md"
        (src_dir / f"mod_{idx:02d}.py").write_text(
            f'DOC_REF = "{target}"\n',
            encoding="utf-8",
        )


def _run_instrumented_build(
    repo: Path,
    cfg: Config,
    db_path: Path,
    *,
    cache: bool,
    expect_docs: int,
    expect_query: str | None = None,
) -> dict[str, int]:
    counts: Counter[str] = Counter()
    real_parse = loading.parse_markdown
    real_scan = references.scan_reference_source
    real_connect = sqlite3.connect

    def counting_parse(text: str) -> ParsedDoc:
        counts["parse_markdown"] += 1
        return real_parse(text)

    def counting_scan(scan_root: Path, ref_rel: str) -> list[ReferenceMention]:
        counts["reference_scans"] += 1
        return real_scan(scan_root, ref_rel)

    def tracing_connect(
        database: str | Path,
        timeout: float = 5.0,
        *,
        check_same_thread: bool = True,
        uri: bool = False,
        factory: type[sqlite3.Connection] = sqlite3.Connection,
    ) -> sqlite3.Connection:
        con = real_connect(
            database,
            timeout=timeout,
            check_same_thread=check_same_thread,
            uri=uri,
            factory=factory,
        )

        def on_sql(sql: str) -> None:
            head = sql.lstrip().upper()
            counts["sqlite_queries"] += 1
            if head.startswith(_DML_PREFIXES):
                counts["sqlite_writes"] += 1
            elif head.startswith("SELECT"):
                counts["sqlite_reads"] += 1

        con.set_trace_callback(on_sql)
        return con

    opts = BuildOptions(semantic=False, build_vectors=False, reference_edges=True, cache=cache)
    with ExitStack() as stack:
        stack.enter_context(patch.object(loading, "parse_markdown", side_effect=counting_parse))
        stack.enter_context(
            patch.object(references, "scan_reference_source", side_effect=counting_scan)
        )
        stack.enter_context(patch.object(sqlite3, "connect", side_effect=tracing_connect))
        index = build_index(repo, cfg, db_path, opts)
        try:
            assert len(index.graph.nodes) == expect_docs
            assert list_issues(index, types=["dangling"]) == []
            if expect_query is not None:
                hits = index.backend.search(expect_query, None, 5)
                assert any(path == "docs/doc-001.md" for path, _ in hits)
        finally:
            index.close()

    return {
        "parse_markdown": counts["parse_markdown"],
        "reference_scans": counts["reference_scans"],
        "sqlite_queries": counts["sqlite_queries"],
        "sqlite_reads": counts["sqlite_reads"],
        "sqlite_writes": counts["sqlite_writes"],
    }


def measure(
    *,
    doc_count: int = DEFAULT_DOC_COUNT,
    ref_count: int = DEFAULT_REF_COUNT,
    disable_warm_cache: bool = False,
) -> dict[str, int]:
    """Run cold, warm, and one-doc-edited index builds and return exact work counts."""
    with tempfile.TemporaryDirectory(prefix="apd-perf-") as tmp:
        root = Path(tmp)
        _seed_workspace(root, doc_count, ref_count)
        cfg = Config(
            roots=["docs"],
            mode="filesystem",
            convention="none",
            reference_include=["src/**/*.py"],
            reference_exclude=[],
        )
        db_path = root / ".agent-practice-docs" / "index.db"
        db_path.parent.mkdir(parents=True, exist_ok=True)

        cold = _run_instrumented_build(root, cfg, db_path, cache=True, expect_docs=doc_count)
        warm = _run_instrumented_build(
            root, cfg, db_path, cache=not disable_warm_cache, expect_docs=doc_count
        )

        edited = root / "docs" / "doc-001.md"
        old_stat = edited.stat()
        edited.write_text(
            edited.read_text(encoding="utf-8") + "\nUpdated note perf-updated-token.\n",
            encoding="utf-8",
        )
        os.utime(edited, ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns + 2_000_000_000))

        edit_one = _run_instrumented_build(
            root,
            cfg,
            db_path,
            cache=True,
            expect_docs=doc_count,
            expect_query="perf-updated-token",
        )

    out: dict[str, int] = {}
    for phase, metrics in (("cold", cold), ("warm", warm), ("edit_one", edit_one)):
        for key, value in sorted(metrics.items()):
            out[f"{phase}.{key}"] = value
    return out


if __name__ == "__main__":
    print(json.dumps(measure(), sort_keys=True))
